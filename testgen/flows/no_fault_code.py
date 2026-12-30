"""Step 7 in a configuration without expected faults (tool)."""
from ..steps import s07_seed_faults as s07

STEP, INPUTS, PROMPT = s07.STEP, [], None


def run(ctx):
    return {"faults_code": []}
