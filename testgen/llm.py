"""Model calls through an OpenAI-compatible API, with an answer cache and cost records."""
import contextlib
import fcntl
import hashlib
import http.client
import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path

from .util import CutAnswer, EndpointClosed, NoAnswer, StepError, escape_surrogates


class RateLimiter:
    """Rate limit shared by all worker processes (state in a locked file)."""

    def __init__(self, cfg):
        service = "\n".join([cfg["base_url"], cfg["model"], json.dumps(cfg.get("request") or {}, sort_keys=True)])
        name = hashlib.sha256(service.encode("utf-8")).hexdigest()[:16]
        self.file = Path(cfg["cache_dir"]) / "rate_limit" / f"{name}.json"
        self.rpm = float(cfg["requests_per_minute"])

    @contextlib.contextmanager
    def _state(self):
        """Read and update the state file under a lock."""
        self.file.parent.mkdir(parents=True, exist_ok=True)
        with open(self.file, "a+", encoding="utf-8") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            f.seek(0)
            try:
                saved = json.loads(f.read())
            except ValueError:
                saved = {}
            state = {"next": 0.0, "refusals": 0, "refused_at": 0.0}
            state.update({k: saved[k] for k in state if k in saved})
            yield state
            f.seek(0)
            f.truncate()
            f.write(json.dumps(state))

    def acquire(self, until=None):
        """Wait for the next free slot and return the time, or None if the slot is after until."""
        while True:
            with self._state() as state:
                now = time.time()
                if state["next"] <= now:
                    state["next"] = now + 60 / self.rpm
                    return now
                if until is not None and state["next"] > until:
                    return None
                wait = state["next"] - now
            time.sleep(wait)

    def on_success(self, sent_at):
        with self._state() as state:
            if sent_at >= state["refused_at"]:
                state["refusals"] = 0

    def on_rate_limit(self, sent_at, retry_after=None):
        """Record a 429 answer and back off."""
        with self._state() as state:
            if sent_at >= state["refused_at"]:
                now = time.time()
                state["refusals"] += 1
                state["refused_at"] = now
                pause = retry_after or min(3600, 15 * 2 ** (state["refusals"] - 1))
                state["next"] = max(state["next"], now + pause)


class LLM:
    def __init__(self, cfg):
        self.cfg = cfg
        self.cache_dir = Path(cfg["cache_dir"])
        self.model = cfg["model"]
        self.limiter = RateLimiter(cfg)

    def describe(self, prompt_id):
        return {"name": self.model, "temperature": self.cfg["temperature"], "prompt_id": prompt_id,
                "profile": self.cfg.get("model_profile"), "max_tokens": self.cfg["max_tokens"],
                "request": self.cfg.get("request") or {}}

    def ask(self, ws, prompt_id, prompt, step, iteration=None, tag=None):
        """Return the answer text and record the call in the cost log of the workspace."""
        start = time.perf_counter()
        usage = {"prompt_tokens": 0, "completion_tokens": 0}
        cache_hit, stats, cut, unanswered = False, {"refused": 0, "waited": 0.0, "said": []}, False, None
        name = step + (f".r{iteration}" if iteration is not None else "") + (f".{tag}" if tag else "") + f".{prompt_id}.txt"
        (ws.subdir("prompts") / name).write_text(prompt, encoding="utf-8")
        key = self._key(prompt)
        cached = self._cache_read(key)
        if cached is not None:
            answer, cache_hit, usage = cached["answer"], True, cached.get("usage") or usage
            cut = cached.get("cut", False)
        else:
            try:
                answer, usage, cut = self._call_api(prompt, stats)
            except NoAnswer as e:
                answer, unanswered = "", e
            else:
                self._cache_write(key, {"answer": answer, "usage": usage, "prompt_id": prompt_id, "cut": cut})
        (ws.subdir("answers") / name).write_text(answer, encoding="utf-8")
        ws.log_cost({
            "step": step, "iteration": iteration, "kind": "llm", "prompt_id": prompt_id, "tag": tag,
            "model": self.model, "tokens_in": usage.get("prompt_tokens", 0),
            "tokens_out": usage.get("completion_tokens", 0), "cost": usage.get("cost"), "prompt_chars": len(prompt),
            "seconds": round(time.perf_counter() - start, 2), "cache_hit": cache_hit,
            "waited": round(stats["waited"], 2), "refused": stats["refused"], "refused_said": stats["said"],
            "cut": cut,
            "unanswered": unanswered is not None,
        })
        if unanswered is not None:
            raise unanswered
        if cut:
            raise CutAnswer(f'the answer was cut at max_tokens ({self.cfg["max_tokens"]})', answer)
        return answer

    def _key(self, prompt):
        """Cache key: the model settings and the prompt."""
        settings = [self.cfg["model"], self.cfg["temperature"], self.cfg["max_tokens"]]
        if self.cfg.get("request"):
            settings.append(json.dumps(self.cfg["request"], sort_keys=True))
        text = "\n".join(str(s) for s in settings) + "\n" + prompt
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    def _cache_read(self, key):
        p = self.cache_dir / f"{key}.json"
        if p.exists():
            return json.loads(p.read_text(encoding="utf-8"))
        return None

    def _cache_write(self, key, value):
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        (self.cache_dir / f"{key}.json").write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")

    def _api_key(self):
        key = os.environ.get(self.cfg["key_env"])
        if not key:
            raise StepError(f'set {self.cfg["key_env"]} to call the model')
        return key

    def _call_api(self, prompt, stats):
        """Return (answer, usage, cut); cut is True if the answer ended at max_tokens."""
        fields = {
            **(self.cfg.get("request") or {}),
            "model": self.cfg["model"],
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": self.cfg["max_tokens"],
            "stream": False,
        }
        if self.cfg["temperature"] is not None:
            fields["temperature"] = self.cfg["temperature"]
        body = json.dumps(fields).encode("utf-8")
        request = urllib.request.Request(
            self.cfg["base_url"].rstrip("/") + "/chat/completions", data=body,
            headers={"Content-Type": "application/json", "Authorization": "Bearer " + self._api_key()})
        timeout = self.cfg["call_timeout"]
        last, failures, give_up_at, timeouts, status = None, 0, None, 0, None
        while failures < 4:
            started = time.time()
            sent_at = self.limiter.acquire(give_up_at)
            stats["waited"] += time.time() - started
            if sent_at is None:
                break
            try:
                with urllib.request.urlopen(request, timeout=timeout) as response:
                    result = json.loads(response.read().decode("utf-8"))
                self.limiter.on_success(sent_at)
                choice = result["choices"][0]
                text = escape_surrogates(choice["message"]["content"])
                if choice.get("finish_reason") == "length":
                    return (text if isinstance(text, str) else ""), result.get("usage", {}), True
                if not isinstance(text, str) or not text.strip():
                    raise KeyError("content")
                return text, result.get("usage", {}), False
            except urllib.error.HTTPError as e:
                message = e.read(2000).decode("utf-8", "replace").strip()
                last, status = f"HTTP {e.code}" + (f": {message[:600]}" if message else ""), e.code
                retry_after = e.headers.get("Retry-After", "")
                limits = {k.lower(): v for k, v in e.headers.items() if "ratelimit" in k.lower() or k.lower() == "retry-after"}
                e.close()
                if e.code == 429:
                    stats["refused"] += 1
                    stats["said"].append({"at": round(time.time(), 1), "said": message, **limits})
                    if give_up_at is None:
                        give_up_at = time.time() + self.cfg["rate_limit_wait"]
                    self.limiter.on_rate_limit(sent_at, int(retry_after) if retry_after.isdigit() else None)
                    continue
                # other client errors are not retried
                if e.code < 500 and e.code not in (408, 499):
                    break
            except (OSError, http.client.HTTPException, LookupError, TypeError, ValueError) as e:
                last, status = type(e).__name__, None
                timeouts += isinstance(e, TimeoutError)
            failures += 1
            if failures < 4:
                time.sleep(5 * failures)
        if failures and timeouts == failures:
            raise NoAnswer(f"no answer within call_timeout ({timeout} s), {failures} tries")
        closed = status in (401, 402, 403) or (status == 429 and sent_at is None)
        raise (EndpointClosed if closed else StepError)(f"model call failed: {last}")
