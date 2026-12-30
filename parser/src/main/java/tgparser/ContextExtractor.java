package tgparser;

import com.github.javaparser.JavaParser;
import com.github.javaparser.ParseResult;
import com.github.javaparser.ParserConfiguration;
import com.github.javaparser.ParserConfiguration.LanguageLevel;
import com.github.javaparser.ast.CompilationUnit;
import com.github.javaparser.ast.ImportDeclaration;
import com.github.javaparser.ast.Node;
import com.github.javaparser.ast.body.BodyDeclaration;
import com.github.javaparser.ast.body.CallableDeclaration;
import com.github.javaparser.ast.body.ClassOrInterfaceDeclaration;
import com.github.javaparser.ast.body.ConstructorDeclaration;
import com.github.javaparser.ast.body.FieldDeclaration;
import com.github.javaparser.ast.body.InitializerDeclaration;
import com.github.javaparser.ast.body.MethodDeclaration;
import com.github.javaparser.ast.body.Parameter;
import com.github.javaparser.ast.body.TypeDeclaration;
import com.github.javaparser.ast.body.VariableDeclarator;
import com.github.javaparser.ast.expr.ArrayAccessExpr;
import com.github.javaparser.ast.expr.AssignExpr;
import com.github.javaparser.ast.expr.BinaryExpr;
import com.github.javaparser.ast.expr.CastExpr;
import com.github.javaparser.ast.expr.ConditionalExpr;
import com.github.javaparser.ast.expr.EnclosedExpr;
import com.github.javaparser.ast.expr.Expression;
import com.github.javaparser.ast.expr.FieldAccessExpr;
import com.github.javaparser.ast.expr.InstanceOfExpr;
import com.github.javaparser.ast.expr.MethodCallExpr;
import com.github.javaparser.ast.expr.NameExpr;
import com.github.javaparser.ast.expr.ObjectCreationExpr;
import com.github.javaparser.ast.expr.SuperExpr;
import com.github.javaparser.ast.expr.UnaryExpr;
import com.github.javaparser.ast.stmt.DoStmt;
import com.github.javaparser.ast.stmt.ExpressionStmt;
import com.github.javaparser.ast.stmt.ForStmt;
import com.github.javaparser.ast.stmt.IfStmt;
import com.github.javaparser.ast.stmt.ReturnStmt;
import com.github.javaparser.ast.stmt.Statement;
import com.github.javaparser.ast.stmt.TryStmt;
import com.github.javaparser.ast.stmt.WhileStmt;
import com.github.javaparser.ast.type.ClassOrInterfaceType;
import com.github.javaparser.resolution.declarations.ResolvedConstructorDeclaration;
import com.github.javaparser.resolution.declarations.ResolvedMethodDeclaration;
import com.github.javaparser.resolution.declarations.ResolvedReferenceTypeDeclaration;
import com.github.javaparser.resolution.declarations.ResolvedValueDeclaration;
import com.github.javaparser.resolution.types.ResolvedType;
import com.github.javaparser.symbolsolver.JavaSymbolSolver;
import com.github.javaparser.symbolsolver.resolution.typesolvers.CombinedTypeSolver;
import com.github.javaparser.symbolsolver.resolution.typesolvers.JarTypeSolver;
import com.github.javaparser.symbolsolver.resolution.typesolvers.JavaParserTypeSolver;
import com.github.javaparser.symbolsolver.resolution.typesolvers.ReflectionTypeSolver;
import com.google.gson.Gson;
import com.google.gson.GsonBuilder;
import com.google.gson.JsonArray;
import com.google.gson.JsonElement;
import com.google.gson.JsonObject;
import com.google.gson.JsonParser;

import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.charset.CharacterCodingException;
import java.nio.charset.CodingErrorAction;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Deque;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import java.util.stream.Collectors;
import java.util.stream.Stream;

/**
 * Collects the context of one method (its class, callees, constants, parameter and return types,
 * call sites) and prints it as JSON.
 *
 * Arguments: --src ROOT --class FQN --method NAME --params "A,B" [--kind method|constructor]
 *            [--cp CLASSPATH] [--max-callers N]
 *        or: --src ROOT [--cp CLASSPATH] --batch JOBS.json
 */
public class ContextExtractor {

    private static final int MAX_SNIPPET_LINES = 30;
    private static final int SNIPPET_WINDOW = 8;
    private static final int MAX_CALLEE_CHARS = 12000;
    private static final int MAX_CALLEE_DEPTH = 2;
    private static final int MAX_TYPE_METHODS = 25;
    private static final int MAX_CONSTANTS = 100;
    private static final int MAX_EXTERNAL_CHARS = 12000;
    private static final int MAX_WRITER_CHARS = 12000;
    private static final int MAX_TYPE_HEADERS = 20;
    private static final int MAX_RELATED_CHARS = 4000;
    private static final int MAX_RELATED_METHODS = 4;
    private static final int MAX_CONSTRUCTIONS = 3;
    private static final int MAX_CALL_SITES = 2000;      // every name match recorded, for checking
    private static final int MAX_PACKAGE_CLASSES = 40;
    private static final Set<String> COMMON_TYPES = Set.of(
            "boolean", "byte", "short", "int", "long", "float", "double", "char", "void",
            "String", "Object", "Boolean", "Byte", "Short", "Integer", "Long", "Float", "Double",
            "Character", "Number", "CharSequence", "Class", "T", "E", "K", "V");

    private static JavaParser parserNew;
    private static JavaParser parserOld;
    private static Path root;
    private static final Map<Path, Optional<CompilationUnit>> parsed = new HashMap<>();
    private static final Map<Path, String> texts = new HashMap<>();
    private static List<Path> allFiles;

    // a method that cannot be extracted; in batch mode the other methods go on
    static class ExtractionError extends RuntimeException {
        ExtractionError(String message) {
            super(message);
        }
    }

    public static void main(String[] args) throws IOException {
        Map<String, String> opt = new HashMap<>();
        for (int i = 0; i + 1 < args.length; i += 2) {
            opt.put(args[i], args[i + 1]);
        }
        root = Paths.get(opt.get("--src"));
        setUpParsers(opt.getOrDefault("--cp", ""));
        if (!opt.containsKey("--batch")) {
            try {
                System.out.println(new GsonBuilder().disableHtmlEscaping().setPrettyPrinting().create().toJson(extract(opt)));
            } catch (ExtractionError e) {
                System.err.println("ContextExtractor: " + e.getMessage());
                System.exit(2);
            }
            return;
        }
        // batch: several methods of the same checkout share one parse of the project
        Gson gson = new GsonBuilder().disableHtmlEscaping().create();
        JsonArray jobs = JsonParser.parseString(read(Paths.get(opt.get("--batch")))).getAsJsonArray();
        for (JsonElement job : jobs) {
            JsonObject j = job.getAsJsonObject();
            Map<String, String> one = new HashMap<>(opt);
            for (String key : j.keySet()) {
                one.put(key, j.get(key).getAsString());
            }
            JsonObject line = new JsonObject();
            line.addProperty("key", j.has("key") ? j.get("key").getAsString() : "");
            try {
                line.add("context", extract(one));
            } catch (RuntimeException | StackOverflowError e) {     // ExtractionError included
                line.addProperty("error", String.valueOf(e.getMessage()));
            }
            System.out.println(gson.toJson(line));
        }
    }

    static JsonObject extract(Map<String, String> opt) throws IOException {
        String rawClass = opt.get("--class");
        String method = opt.get("--method");
        String kind = opt.getOrDefault("--kind", "method");
        int maxCallers = Integer.parseInt(opt.getOrDefault("--max-callers", "8"));
        List<String> params = new ArrayList<>();
        for (String p : opt.getOrDefault("--params", "").split(",")) {
            if (!p.trim().isEmpty()) {
                params.add(p.trim());
            }
        }

        // "$" is first tried as part of the name ($Gson$Types), then as the separator of a nested class
        String[] segments = null;
        Path file = null;
        for (String fqn : new String[]{rawClass, rawClass.replace('$', '.')}) {
            segments = fqn.split("\\.");
            for (int k = segments.length; k >= 1 && file == null; k--) {
                Path candidate = root.resolve(String.join("/", Arrays.copyOfRange(segments, 0, k)) + ".java");
                if (Files.isRegularFile(candidate)) {
                    file = candidate;
                }
            }
            if (file != null) {
                break;
            }
        }
        if (file == null) {
            fail("source file not found for " + rawClass);
        }
        String simpleClass = segments[segments.length - 1];

        String text = read(file);
        String[] lines = text.split("\n", -1);
        CompilationUnit cu = parse(file);
        if (cu == null) {
            fail("cannot parse " + file);
        }
        TypeDeclaration<?> type = findType(cu, simpleClass);
        if (type == null) {
            fail("type " + simpleClass + " not found in " + file);
        }

        boolean wantConstructor = kind.equals("constructor") || method.equals(simpleClass) || method.equals("<init>");
        List<CallableDeclaration<?>> candidates = new ArrayList<>();
        if (wantConstructor) {
            candidates.addAll(type.getConstructors());
        } else {
            for (MethodDeclaration m : type.getMethods()) {
                if (m.getNameAsString().equals(method)) {
                    candidates.add(m);
                }
            }
        }
        List<CallableDeclaration<?>> sameCount = candidates.stream()
                .filter(c -> c.getParameters().size() == params.size()).collect(Collectors.toList());
        List<CallableDeclaration<?>> sameTypes = sameCount.stream()
                .filter(c -> erasedTypes(c).equals(params)).collect(Collectors.toList());
        // the benchmark list sometimes names the wrapper (Boolean) where the code has the primitive (boolean)
        List<String> unboxedParams = params.stream().map(ContextExtractor::unbox).collect(Collectors.toList());
        List<CallableDeclaration<?>> sameUnboxed = sameCount.stream()
                .filter(c -> erasedTypes(c).stream().map(ContextExtractor::unbox).collect(Collectors.toList())
                        .equals(unboxedParams)).collect(Collectors.toList());
        CallableDeclaration<?> focal;
        boolean ambiguous = false;
        if (sameTypes.size() >= 1) {
            focal = sameTypes.get(0);
            ambiguous = sameTypes.size() > 1;
        } else if (sameUnboxed.size() >= 1) {
            focal = sameUnboxed.get(0);
            ambiguous = sameUnboxed.size() > 1;
        } else if (sameCount.size() >= 1) {
            focal = sameCount.get(0);
            ambiguous = sameCount.size() > 1;
        } else if (candidates.size() >= 1) {
            focal = candidates.get(0);
            ambiguous = true;
        } else {
            throw new ExtractionError("method " + method + " not found in " + simpleClass);
        }

        JsonObject out = new JsonObject();

        JsonObject f = new JsonObject();
        f.addProperty("file", root.relativize(file).toString().replace('\\', '/'));
        f.addProperty("start_line", focal.getBegin().get().line);
        f.addProperty("end_line", focal.getEnd().get().line);
        String focalSource = slice(lines, focal.getBegin().get().line, focal.getEnd().get().line);
        f.addProperty("source", focalSource);
        f.addProperty("javadoc", focal.getComment().map(c -> c.toString().trim()).orElse(""));
        f.addProperty("declaration", focal.getDeclarationAsString(true, true, true));
        f.addProperty("is_constructor", wantConstructor);
        f.addProperty("is_static", focal instanceof MethodDeclaration && ((MethodDeclaration) focal).isStatic());
        f.addProperty("ambiguous", ambiguous);
        out.add("focal", f);

        JsonObject c = new JsonObject();
        c.addProperty("name", simpleClass);
        c.addProperty("package", cu.getPackageDeclaration().map(p -> p.getNameAsString()).orElse(""));
        c.addProperty("kind", kindOf(type));
        c.addProperty("is_nested", type.isNestedType());
        JsonArray fields = new JsonArray();
        for (FieldDeclaration fd : type.getFields()) {
            fields.add(oneLine(fd.toString()));
        }
        c.add("fields", fields);
        JsonArray constructors = new JsonArray();
        for (ConstructorDeclaration cd : type.getConstructors()) {
            constructors.add(cd.getDeclarationAsString(true, true, true));
        }
        c.add("constructors", constructors);
        JsonArray methods = new JsonArray();
        for (MethodDeclaration md : type.getMethods()) {
            methods.add(md.getDeclarationAsString(true, true, true));
        }
        c.add("methods", methods);
        out.add("class", c);

        JsonArray imports = new JsonArray();
        cu.getImports().forEach(i -> imports.add(i.toString().trim()));
        out.add("imports", imports);

        // callees
        JsonArray callees = new JsonArray();
        Set<String> seen = new LinkedHashSet<>();
        for (MethodCallExpr call : focal.findAll(MethodCallExpr.class)) {
            String key = call.getScope().map(Node::toString).orElse("") + "." + call.getNameAsString()
                    + "/" + call.getArguments().size();
            if (!seen.add(key)) {
                continue;
            }
            JsonObject o = new JsonObject();
            o.addProperty("name", call.getNameAsString());
            o.addProperty("scope", call.getScope().map(Node::toString).orElse(""));
            o.addProperty("args", call.getArguments().size());
            o.addProperty("same_class", sameClassTarget(type, call, focal) != null);
            callees.add(o);
        }
        out.add("callees", callees);

        // sources of the callees in the same class, two levels
        JsonArray calleeSources = new JsonArray();
        StringBuilder reachedText = new StringBuilder(focalSource);
        Set<MethodDeclaration> included = new LinkedHashSet<>();
        JsonArray calleesDeclared = new JsonArray();
        Set<MethodDeclaration> overBudget = new LinkedHashSet<>();
        Deque<Object[]> queue = new ArrayDeque<>();
        queue.add(new Object[]{focal, 0});
        int calleeChars = 0;
        while (!queue.isEmpty()) {
            Object[] item = queue.poll();
            Node node = (Node) item[0];
            int depth = (Integer) item[1];
            if (depth >= MAX_CALLEE_DEPTH) {
                continue;
            }
            for (MethodCallExpr call : node.findAll(MethodCallExpr.class)) {
                MethodDeclaration target = sameClassTarget(type, call, focal);
                if (target == null || !included.add(target)) {
                    continue;
                }
                String source = slice(lines, target.getBegin().get().line, target.getEnd().get().line);
                if (calleeChars + source.length() > MAX_CALLEE_CHARS) {
                    included.remove(target);
                    if (overBudget.add(target)) {
                        JsonObject o = new JsonObject();
                        o.addProperty("declaration", target.getDeclarationAsString(true, true, true));
                        o.addProperty("depth", depth + 1);
                        calleesDeclared.add(o);
                    }
                    continue;
                }
                calleeChars += source.length();
                JsonObject o = new JsonObject();
                o.addProperty("declaration", target.getDeclarationAsString(true, true, true));
                o.addProperty("depth", depth + 1);
                o.addProperty("source", source);
                calleeSources.add(o);
                reachedText.append('\n').append(source);
                queue.add(new Object[]{target, depth + 1});
            }
        }
        out.add("callee_sources", calleeSources);
        out.add("callees_declared", calleesDeclared);      // reached, but the source did not fit the budget

        // constants
        JsonArray constants = new JsonArray();
        Set<String> names = new LinkedHashSet<>();
        Matcher matcher = Pattern.compile("\\b[A-Z][A-Z0-9_]{2,}\\b").matcher(reachedText);
        while (matcher.find()) {
            names.add(matcher.group());
        }
        // resolved constants first (LIMIT, Other.LIMIT, inherited)
        Set<String> solved = new LinkedHashSet<>();
        List<Node> reachedNodes = new ArrayList<>();
        reachedNodes.add(focal);
        reachedNodes.addAll(included);
        for (Node reachedNode : reachedNodes) {
            List<Expression> references = new ArrayList<>(reachedNode.findAll(NameExpr.class));
            references.addAll(reachedNode.findAll(FieldAccessExpr.class));
            for (Expression reference : references) {
                FieldDeclaration fd = constants.size() >= MAX_CONSTANTS ? null : constantDeclaration(reference);
                if (fd == null) {
                    continue;
                }
                String name = reference instanceof NameExpr ? ((NameExpr) reference).getNameAsString()
                        : ((FieldAccessExpr) reference).getNameAsString();
                String owner = fd.findAncestor(TypeDeclaration.class).map(t -> t.getNameAsString()).orElse("");
                if (solved.add(owner + "." + name)) {
                    constants.add(constant(name, fd, owner));
                    names.remove(name);
                }
            }
        }
        // unresolved names: this class, then static imports
        for (String name : names) {
            if (constants.size() >= MAX_CONSTANTS) {
                break;
            }
            Optional<FieldDeclaration> own = type.getFieldByName(name);
            if (own.isPresent()) {
                constants.add(constant(name, own.get(), simpleClass));
                continue;
            }
            for (ImportDeclaration imp : cu.getImports()) {
                if (!imp.isStatic()) {
                    continue;
                }
                String target = imp.getNameAsString();
                if (!imp.isAsterisk()) {
                    if (!target.endsWith("." + name)) {
                        continue;
                    }
                    target = target.substring(0, target.length() - name.length() - 1);
                }
                Path other = root.resolve(target.replace('.', '/') + ".java");
                CompilationUnit otherCu = Files.isRegularFile(other) ? parse(other) : null;
                if (otherCu == null) {
                    continue;
                }
                String otherName = target.substring(target.lastIndexOf('.') + 1);
                TypeDeclaration<?> otherType = findType(otherCu, otherName);
                Optional<FieldDeclaration> fd = otherType == null ? Optional.empty() : otherType.getFieldByName(name);
                if (fd.isPresent()) {
                    constants.add(constant(name, fd.get(), target));
                    break;
                }
            }
        }
        out.add("constants", constants);

        // callees in other project classes
        JsonArray externalCallees = new JsonArray();
        Set<String> seenExternal = new LinkedHashSet<>();
        int externalChars = 0;
        List<Node> externalNodes = new ArrayList<>();      // the sources of other classes that are shown
        for (MethodCallExpr call : allOf(reachedNodes, MethodCallExpr.class)) {
            if (sameClassTarget(type, call, focal) != null) {
                continue;
            }
            try {
                ResolvedMethodDeclaration resolvedCall = call.resolve();
                Optional<Node> ast = resolvedCall.toAst();      // present only for methods declared in the project
                if (!ast.isPresent() || !(ast.get() instanceof MethodDeclaration) || ast.get() == focal) {
                    continue;
                }
                String signature = resolvedCall.getQualifiedSignature();
                if (!seenExternal.add(signature)) {
                    continue;
                }
                MethodDeclaration md = (MethodDeclaration) ast.get();
                String source = md.getTokenRange().map(Object::toString).orElse(md.toString());
                JsonObject o = new JsonObject();
                o.addProperty("signature", signature);
                o.addProperty("called_from", focal.isAncestorOf(call) ? "method" : "reached");
                o.addProperty("declaration", md.getDeclarationAsString(true, true, true));
                if (externalChars + source.length() <= MAX_EXTERNAL_CHARS) {
                    o.addProperty("source", source);
                    externalChars += source.length();
                    addOwnParse(externalNodes, md);
                }
                externalCallees.add(o);
            } catch (RuntimeException | StackOverflowError e) {
                // library or unresolved call: no source to show
            }
        }
        // constructors of the project classes the method instantiates
        for (ObjectCreationExpr creation : allOf(reachedNodes, ObjectCreationExpr.class)) {
            String created = creation.getType().getNameWithScope();
            TypeDeclaration<?> createdType = createdType(cu, file, creation);
            if (createdType == null) {
                continue;
            }
            String exact = null;        // the constructor the symbol solver picks, when it can
            String exactQualified = null;
            try {
                Optional<?> ast = creation.resolve().toAst();
                exactQualified = creation.resolve().getQualifiedSignature();
                if (ast.isPresent() && ast.get() instanceof ConstructorDeclaration) {
                    exact = ((ConstructorDeclaration) ast.get()).getSignature().asString();
                }
            } catch (RuntimeException | StackOverflowError e) {
                // fall back to the constructors that take this many arguments
            }
            for (ConstructorDeclaration cd : createdType.getConstructors()) {
                if (cd == focal || !argumentsFit(cd, creation.getArguments().size())
                        || exact != null && !exact.equals(cd.getSignature().asString())) {
                    continue;
                }
                String signature = created + "." + cd.getSignature().asString();
                if (!seenExternal.add(signature)) {
                    continue;
                }
                String source = cd.getTokenRange().map(Object::toString).orElse(cd.toString());
                JsonObject o = new JsonObject();
                o.addProperty("signature", signature);
                o.addProperty("declaration", cd.getDeclarationAsString(true, true, true));
                o.addProperty("constructor", true);
                o.addProperty("called_from", focal.isAncestorOf(creation) ? "method" : "reached");
                if (exact != null && exactQualified != null) {
                    o.addProperty("resolved_signature", exactQualified);
                }
                if (externalChars + source.length() <= MAX_EXTERNAL_CHARS) {
                    o.addProperty("source", source);
                    externalChars += source.length();
                    addOwnParse(externalNodes, cd);
                }
                externalCallees.add(o);
            }
        }
        out.add("external_callees", externalCallees);

        // fields used and the methods that write them
        // class + project superclasses, nearest first
        List<TypeDeclaration<?>> lineage = new ArrayList<>();
        lineage.add(type);
        {
            TypeDeclaration<?> at = type;
            CompilationUnit atCu = cu;
            Path atFile = file;
            while (lineage.size() < 5 && at instanceof ClassOrInterfaceDeclaration
                    && !((ClassOrInterfaceDeclaration) at).isInterface()
                    && !((ClassOrInterfaceDeclaration) at).getExtendedTypes().isEmpty()) {
                String superName = ((ClassOrInterfaceDeclaration) at).getExtendedTypes(0).getNameAsString();
                Path superFile = locate(atCu, atFile, superName);
                CompilationUnit superCu = superFile == null ? null : parse(superFile);
                TypeDeclaration<?> superType = superCu == null ? null : findType(superCu, superName);
                if (superType == null) {
                    break;      // a library class: no source in the project
                }
                lineage.add(superType);
                at = superType;
                atCu = superCu;
                atFile = superFile;
            }
        }
        Set<String> fieldNames = new LinkedHashSet<>();
        Map<String, JsonObject> inherited = new LinkedHashMap<>();
        for (TypeDeclaration<?> t : lineage) {
            for (FieldDeclaration fd : t.getFields()) {
                if (fd.isStatic() && fd.isFinal() || t != type && fd.isPrivate()) {
                    continue;       // a constant, or a field the class cannot name
                }
                for (VariableDeclarator v : fd.getVariables()) {
                    if (fieldNames.add(v.getNameAsString()) && t != type) {
                        JsonObject o = new JsonObject();
                        o.addProperty("name", v.getNameAsString());
                        o.addProperty("declaration", declarationOf(fd, v.getNameAsString()));
                        o.addProperty("declared_in", t.getNameAsString());
                        inherited.put(v.getNameAsString(), o);
                    }
                }
            }
        }
        Set<String> fieldsUsed = new LinkedHashSet<>(fieldsTouched(focal, fieldNames, false));
        for (MethodDeclaration m : included) {
            fieldsUsed.addAll(fieldsTouched(m, fieldNames, false));
        }
        JsonArray used = new JsonArray();
        fieldsUsed.forEach(used::add);
        out.add("fields_used", used);
        JsonArray inheritedUsed = new JsonArray();
        fieldsUsed.stream().filter(inherited::containsKey).forEach(n -> inheritedUsed.add(inherited.get(n)));
        out.add("inherited_fields", inheritedUsed);
        JsonArray writers = new JsonArray();
        int writerChars = 0;
        if (!fieldsUsed.isEmpty()) {
            // constructors first, then public methods, then the rest
            List<CallableDeclaration<?>> ordered = new ArrayList<>(type.getConstructors());
            List<MethodDeclaration> methodsByAccess = new ArrayList<>(type.getMethods());
            methodsByAccess.sort((a, b) -> Boolean.compare(b.isPublic(), a.isPublic()));
            ordered.addAll(methodsByAccess);
            Set<String> writerNames = new LinkedHashSet<>();
            for (CallableDeclaration<?> m : ordered) {
                if (m == focal || included.contains(m)) {
                    continue;
                }
                Set<String> written = fieldsTouched(m, fieldsUsed, true);
                if (written.isEmpty()) {
                    continue;
                }
                boolean isConstructor = m instanceof ConstructorDeclaration;
                if (!isConstructor) {
                    writerNames.add(m.getNameAsString());
                }
                JsonObject o = new JsonObject();
                o.addProperty("declaration", m.getDeclarationAsString(true, true, true));
                o.addProperty("constructor", isConstructor);
                JsonArray w = new JsonArray();
                written.forEach(w::add);
                o.add("writes", w);
                String source = slice(lines, m.getBegin().get().line, m.getEnd().get().line);
                if ((m.isPublic() || isConstructor) && writerChars + source.length() <= MAX_WRITER_CHARS) {
                    o.addProperty("source", source);
                    writerChars += source.length();
                }
                writers.add(o);
            }
            // same for the superclasses, without overridden methods
            for (int k = 1; k < lineage.size(); k++) {
                TypeDeclaration<?> t = lineage.get(k);
                List<TypeDeclaration<?>> nearer = lineage.subList(0, k);
                List<CallableDeclaration<?>> members = new ArrayList<>(t.getConstructors());
                for (MethodDeclaration m : t.getMethods()) {
                    boolean overridden = nearer.stream().anyMatch(n -> n.getMethods().stream().anyMatch(x ->
                            x.getNameAsString().equals(m.getNameAsString())
                            && x.getParameters().size() == m.getParameters().size()));
                    if (!m.isPrivate() && !overridden) {
                        members.add(m);
                    }
                }
                Set<String> reachable = fieldsOf(lineage, k, fieldsUsed);
                for (CallableDeclaration<?> m : members) {
                    Set<String> written = fieldsTouched(m, reachable, true);
                    if (written.isEmpty()) {
                        continue;
                    }
                    boolean isConstructor = m instanceof ConstructorDeclaration;
                    if (!isConstructor) {
                        writerNames.add(m.getNameAsString());
                    }
                    JsonObject o = new JsonObject();
                    o.addProperty("declaration", m.getDeclarationAsString(true, true, true));
                    o.addProperty("declared_in", t.getNameAsString());
                    o.addProperty("constructor", isConstructor);
                    JsonArray w = new JsonArray();
                    written.forEach(w::add);
                    o.add("writes", w);
                    String source = m.getTokenRange().map(Object::toString).orElse(m.toString());
                    if ((m.isPublic() || isConstructor) && writerChars + source.length() <= MAX_WRITER_CHARS) {
                        o.addProperty("source", source);
                        writerChars += source.length();
                    }
                    writers.add(o);
                }
            }
            // nested classes that write fields of the outer class
            for (TypeDeclaration<?> nested : type.findAll(TypeDeclaration.class)) {
                if (nested == type || staticType(nested)) {
                    continue;
                }
                Set<String> outerFields = new LinkedHashSet<>(fieldsUsed);
                for (Node n = nested; n != null && n != type; n = n.getParentNode().orElse(null)) {
                    if (n instanceof TypeDeclaration) {
                        TypeDeclaration<?> between = (TypeDeclaration<?>) n;
                        if (staticType(between)) {
                            outerFields.clear();
                        }
                        between.getFields().forEach(fd -> fd.getVariables().forEach(v -> outerFields.remove(v.getNameAsString())));
                    }
                }
                if (outerFields.isEmpty()) {
                    continue;
                }
                for (MethodDeclaration m : nested.getMethods()) {
                    if (m == focal) {
                        continue;
                    }
                    Set<String> written = fieldsTouched(m, outerFields, true);
                    if (written.isEmpty()) {
                        continue;
                    }
                    JsonObject o = new JsonObject();
                    o.addProperty("declaration", m.getDeclarationAsString(true, true, true));
                    o.addProperty("declared_in", nested.getNameAsString());
                    o.addProperty("constructor", false);
                    JsonArray w = new JsonArray();
                    written.forEach(w::add);
                    o.add("writes", w);
                    String source = slice(lines, m.getBegin().get().line, m.getEnd().get().line);
                    if (writerChars + source.length() <= MAX_WRITER_CHARS) {
                        o.addProperty("source", source);
                        writerChars += source.length();
                    }
                    writers.add(o);
                }
            }
            // indirect writers (beginObject -> open -> push)
            Map<MethodDeclaration, String> changesThrough = new LinkedHashMap<>();
            boolean grew = !writerNames.isEmpty();
            while (grew) {
                grew = false;
                for (MethodDeclaration m : type.getMethods()) {
                    if (m == focal || included.contains(m) || m.getNameAsString().equals(method)
                            || writerNames.contains(m.getNameAsString())) {
                        continue;
                    }
                    for (MethodCallExpr call : m.findAll(MethodCallExpr.class)) {
                        boolean own = !call.getScope().isPresent() || call.getScope().get().toString().equals("this");
                        if (own && writerNames.contains(call.getNameAsString())) {
                            changesThrough.put(m, call.getNameAsString());
                            writerNames.add(m.getNameAsString());
                            grew = true;
                            break;
                        }
                    }
                }
            }
            // initializer blocks that set these fields
            for (int k = 0; k < lineage.size(); k++) {
                TypeDeclaration<?> t = lineage.get(k);
                Set<String> reachable = fieldsOf(lineage, k, fieldsUsed);
                for (BodyDeclaration<?> member : t.getMembers()) {
                    if (!(member instanceof InitializerDeclaration)
                            || ((InitializerDeclaration) member).isStatic()) {
                        continue;
                    }
                    Set<String> written = fieldsTouched(member, reachable, true);
                    boolean through = member.findAll(MethodCallExpr.class).stream().anyMatch(call ->
                            (!call.getScope().isPresent() || call.getScope().get().toString().equals("this"))
                            && writerNames.contains(call.getNameAsString()));
                    if (written.isEmpty() && !through) {
                        continue;
                    }
                    JsonObject o = new JsonObject();
                    o.addProperty("declaration", "instance initializer block of " + t.getNameAsString());
                    o.addProperty("declared_in", t.getNameAsString());
                    o.addProperty("constructor", true);
                    o.addProperty("initializer", true);
                    JsonArray w = new JsonArray();
                    written.forEach(w::add);
                    o.add("writes", w);
                    o.addProperty("source", member.getTokenRange().map(Object::toString).orElse(member.toString()));
                    writers.add(o);
                }
            }
            for (Map.Entry<MethodDeclaration, String> e : changesThrough.entrySet()) {
                MethodDeclaration m = e.getKey();
                if (!m.isPublic()) {
                    continue;
                }
                JsonObject o = new JsonObject();
                o.addProperty("declaration", m.getDeclarationAsString(true, true, true));
                o.addProperty("constructor", false);
                o.addProperty("through", e.getValue());
                o.add("writes", new JsonArray());
                String source = slice(lines, m.getBegin().get().line, m.getEnd().get().line);
                if (writerChars + source.length() <= MAX_WRITER_CHARS) {
                    o.addProperty("source", source);
                    writerChars += source.length();
                }
                writers.add(o);
            }
        }
        out.add("state_writers", writers);

        // overloads, and methods with the same parameters and a similar name
        JsonArray overloads = new JsonArray();
        JsonArray siblings = new JsonArray();
        int relatedChars = 0;
        int overloadsTotal = 0;
        int overloadsAsCallees = 0;
        List<String> focalTypes = erasedTypes(focal);
        for (MethodDeclaration m : type.getMethods()) {
            if (m == focal) {
                continue;
            }
            boolean sameName = m.getNameAsString().equals(method);
            if (sameName) {
                overloadsTotal++;
            }
            if (included.contains(m)) {
                overloadsAsCallees += sameName ? 1 : 0;
                continue;       // shown among the callees already
            }
            boolean similar = !sameName && focal instanceof MethodDeclaration
                    && erasedTypes(m).equals(focalTypes)
                    && m.getType().asString().equals(((MethodDeclaration) focal).getType().asString())
                    && commonPrefix(m.getNameAsString(), method) >= 4;
            if (!sameName && !similar) {
                continue;
            }
            JsonArray target = sameName ? overloads : siblings;
            if (target.size() >= MAX_RELATED_METHODS) {
                continue;
            }
            JsonObject o = new JsonObject();
            o.addProperty("declaration", m.getDeclarationAsString(true, true, true));
            String source = slice(lines, m.getBegin().get().line, m.getEnd().get().line);
            if (relatedChars + source.length() <= MAX_RELATED_CHARS) {
                o.addProperty("source", source);
                relatedChars += source.length();
            }
            target.add(o);
        }
        out.add("overloads", overloads);
        out.addProperty("overloads_total", overloadsTotal);                 // in this class, the focal method excluded
        out.addProperty("overloads_as_callees", overloadsAsCallees);
        out.addProperty("overloads_omitted", overloadsTotal - overloadsAsCallees - overloads.size());
        out.add("siblings", siblings);

        // declarations in the super types that the method implements or overrides
        JsonObject hierarchy = new JsonObject();
        JsonArray supers = new JsonArray();
        JsonArray contracts = new JsonArray();
        Map<String, String> superSignatures = new LinkedHashMap<>();   // signature -> declaring type
        Deque<Object[]> pending = new ArrayDeque<>();
        Set<String> visitedTypes = new LinkedHashSet<>();
        pending.add(new Object[]{type, cu, file, 0});
        while (!pending.isEmpty()) {
            Object[] item = pending.poll();
            TypeDeclaration<?> current = (TypeDeclaration<?>) item[0];
            if (!(current instanceof ClassOrInterfaceDeclaration) || (int) item[3] >= 4) {
                continue;
            }
            ClassOrInterfaceDeclaration decl = (ClassOrInterfaceDeclaration) current;
            List<String> superNames = new ArrayList<>();
            decl.getExtendedTypes().forEach(st -> superNames.add(st.getNameAsString()));
            decl.getImplementedTypes().forEach(st -> superNames.add(st.getNameAsString()));
            for (String superName : superNames) {
                if (!visitedTypes.add(superName)) {
                    continue;
                }
                supers.add(superName);
                Path superFile = locate((CompilationUnit) item[1], (Path) item[2], superName);
                CompilationUnit superCu = superFile == null ? null : parse(superFile);
                TypeDeclaration<?> superType = superCu == null ? null : findType(superCu, superName);
                if (superType == null) {
                    continue;
                }
                pending.add(new Object[]{superType, superCu, superFile, (int) item[3] + 1});
                if (wantConstructor) {
                    continue;
                }
                for (MethodDeclaration m : superType.getMethods()) {
                    if (m.getNameAsString().equals(method) && m.getParameters().size() == params.size()) {
                        JsonObject o = new JsonObject();
                        o.addProperty("declared_in", superName);
                        o.addProperty("declaration", m.getDeclarationAsString(true, true, true));
                        o.addProperty("javadoc", m.getComment().map(doc -> doc.toString().trim()).orElse(""));
                        contracts.add(o);
                        String sig = qualifiedSignature(m);
                        if (sig != null) {
                            superSignatures.put(sig, superName);
                        }
                    }
                }
            }
        }
        hierarchy.add("super_types", supers);
        hierarchy.add("overridden_declarations", contracts);
        out.add("hierarchy", hierarchy);

        // class names of the package
        JsonArray packageClasses = new JsonArray();
        try (Stream<Path> siblingsOfFile = Files.list(file.getParent())) {
            siblingsOfFile.map(p -> p.getFileName().toString()).filter(n -> n.endsWith(".java")).sorted()
                    .limit(MAX_PACKAGE_CLASSES).forEach(n -> packageClasses.add(n.substring(0, n.length() - 5)));
        }
        out.add("package_classes", packageClasses);

        // project classes among the parameter and return types
        JsonArray types = new JsonArray();
        Set<String> typeNames = new LinkedHashSet<>();
        for (Parameter p : focal.getParameters()) {
            typeNames.add(elementType(erase(p.getType().asString())));
        }
        if (focal instanceof MethodDeclaration) {
            typeNames.add(elementType(erase(((MethodDeclaration) focal).getType().asString())));
        }
        typeNames.remove(simpleClass);
        for (String name : typeNames) {
            if (COMMON_TYPES.contains(name)) {
                continue;
            }
            Path typeFile = locate(cu, file, name);
            CompilationUnit typeCu = typeFile == null ? null : parse(typeFile);
            TypeDeclaration<?> decl = typeCu == null ? null : findType(typeCu, name);
            if (decl == null) {
                continue;
            }
            JsonObject o = new JsonObject();
            o.addProperty("name", name);
            o.addProperty("package", typeCu.getPackageDeclaration().map(p -> p.getNameAsString()).orElse(""));
            o.addProperty("kind", kindOf(decl));
            JsonArray cons = new JsonArray();
            for (ConstructorDeclaration cd : decl.getConstructors()) {
                if (!cd.isPrivate()) {
                    cons.add(cd.getDeclarationAsString(true, true, true));
                }
            }
            o.add("constructors", cons);
            JsonArray ms = new JsonArray();
            boolean isInterface = decl instanceof ClassOrInterfaceDeclaration && ((ClassOrInterfaceDeclaration) decl).isInterface();
            int skipped = 0;
            for (MethodDeclaration md : decl.getMethods()) {
                if (!md.isPublic() && !isInterface) {
                    continue;
                }
                if (ms.size() < MAX_TYPE_METHODS) {
                    ms.add(md.getDeclarationAsString(true, true, true));
                } else {
                    skipped++;
                }
            }
            o.add("methods", ms);
            o.addProperty("methods_not_shown", skipped);
            types.add(o);
        }
        out.add("types", types);

        String focalSignature = qualifiedSignature(focal);

        // every reference in the shown code and what the context has for it:
        // full (source or members), partial (declaration or header) or none
        Map<String, String> providedMethods = new HashMap<>();
        for (MethodDeclaration md : type.getMethods()) {
            String sig = qualifiedSignature(md);
            if (sig != null) {
                providedMethods.put(sig, included.contains(md) ? "full" : "partial");
            }
        }
        for (ConstructorDeclaration cd : type.getConstructors()) {
            String sig = qualifiedSignature(cd);
            if (sig != null) {
                providedMethods.put(sig, "partial");
            }
        }
        if (focalSignature != null) {
            providedMethods.put(focalSignature, "full");
        }
        for (JsonElement e : externalCallees) {
            JsonObject o = e.getAsJsonObject();
            String key = (o.has("resolved_signature") ? o.get("resolved_signature") : o.get("signature")).getAsString();
            providedMethods.put(key, o.has("source") ? "full" : "partial");
        }
        Set<String> lineageNames = new LinkedHashSet<>();
        for (TypeDeclaration<?> t : lineage) {
            t.getFullyQualifiedName().ifPresent(lineageNames::add);
        }
        Set<String> fullTypes = new LinkedHashSet<>(lineageNames);
        for (JsonElement e : types) {
            JsonObject o = e.getAsJsonObject();
            String pkg = o.get("package").getAsString();
            fullTypes.add((pkg.isEmpty() ? "" : pkg + ".") + o.get("name").getAsString());
        }
        Set<String> constantNames = new LinkedHashSet<>();
        for (JsonElement e : constants) {
            constantNames.add(e.getAsJsonObject().get("name").getAsString());
        }
        Set<String> inheritedNames = new LinkedHashSet<>();
        for (JsonElement e : inheritedUsed) {
            inheritedNames.add(e.getAsJsonObject().get("name").getAsString());
        }
        Map<String, JsonObject> headers = new LinkedHashMap<>();
        Map<String, JsonObject> otherFields = new LinkedHashMap<>();
        JsonArray references = new JsonArray();
        Set<String> seenReferences = new LinkedHashSet<>();
        // "method": the focal method, "reached": a method of the same class shown with it,
        // "external": a shown method of another class (its references are recorded, not followed)
        List<Object[]> scopes = new ArrayList<>();
        scopes.add(new Object[]{focal, "method"});
        included.forEach(m -> scopes.add(new Object[]{m, "reached"}));
        externalNodes.forEach(m -> scopes.add(new Object[]{m, "external"}));
        for (Object[] scopeItem : scopes) {
            Node scope = (Node) scopeItem[0];
            String where = (String) scopeItem[1];
            boolean collect = !where.equals("external");
            String beyond = "beyond the depth of the collection";

            for (MethodCallExpr call : scope.findAll(MethodCallExpr.class)) {
                int line = call.getName().getBegin().get().line;
                String shown = call.getNameAsString() + "/" + call.getArguments().size();
                try {
                    ResolvedMethodDeclaration r = call.resolve();
                    String sig = r.getQualifiedSignature();
                    boolean inProject = r.toAst().isPresent();
                    boolean noBody = inProject && r.toAst().get() instanceof MethodDeclaration
                            && !((MethodDeclaration) r.toAst().get()).getBody().isPresent();
                    String level = inProject ? providedMethods.getOrDefault(sig, "none") : "none";
                    if (noBody && level.equals("full")) {
                        level = "partial";
                    }
                    reference(references, seenReferences, where, "call", shown, line, true, sig, inProject, level,
                            !inProject ? "library" : level.equals("none") ? (collect ? "not collected" : beyond)
                            : noBody ? "declared without a body (interface or abstract): the object decides what runs"
                            : level.equals("partial") ? "source over the budget" : null);
                } catch (RuntimeException | StackOverflowError e) {
                    MethodDeclaration byName = sameClassTarget(type, call, focal);
                    if (byName != null) {       // the only method of the class with this name and argument count
                        reference(references, seenReferences, where, "call", shown, line, false,
                                simpleClass + "." + byName.getSignature().asString(), true,
                                included.contains(byName) ? "full" : "partial",
                                included.contains(byName) ? null : "source over the budget");
                    } else {
                        reference(references, seenReferences, where, "call", shown, line, false, null, null, "none", "unresolved");
                    }
                }
            }
            for (ObjectCreationExpr creation : scope.findAll(ObjectCreationExpr.class)) {
                int line = creation.getBegin().get().line;
                String shown = "new " + creation.getType().getNameAsString() + "/" + creation.getArguments().size();
                try {
                    ResolvedConstructorDeclaration r = creation.resolve();
                    String sig = r.getQualifiedSignature();
                    boolean declared = r.toAst().isPresent();
                    boolean inProject = declared || r.declaringType().toAst().isPresent();
                    String level = !inProject ? "none" : !declared ? "full" : providedMethods.getOrDefault(sig, "none");
                    reference(references, seenReferences, where, "creation", shown, line, true, sig, inProject, level,
                            !inProject ? "library" : !declared ? "default constructor: nothing to show"
                            : level.equals("none") ? (collect ? "not collected" : beyond)
                            : level.equals("partial") ? "source over the budget" : null);
                } catch (RuntimeException | StackOverflowError e) {
                    reference(references, seenReferences, where, "creation", shown, line, false, null, null, "none", "unresolved");
                }
            }
            List<Expression> valueNames = new ArrayList<>(scope.findAll(NameExpr.class));
            valueNames.addAll(scope.findAll(FieldAccessExpr.class));
            for (Expression e : valueNames) {
                int line = e.getBegin().get().line;
                String name = e instanceof NameExpr ? ((NameExpr) e).getNameAsString() : ((FieldAccessExpr) e).getNameAsString();
                try {
                    ResolvedValueDeclaration d = e instanceof NameExpr
                            ? ((NameExpr) e).resolve() : ((FieldAccessExpr) e).resolve();
                    if (d.isEnumConstant()) {
                        ResolvedType et = d.getType();
                        String qn = et.asReferenceType().getQualifiedName();
                        Node ast = et.asReferenceType().getTypeDeclaration().flatMap(x -> x.toAst()).orElse(null);
                        String level = ast == null ? "none" : typeLevel(qn, ast, fullTypes, headers, collect);
                        reference(references, seenReferences, where, "enum constant", name, line, true, qn + "." + name, ast != null,
                                level, ast == null ? "library" : level.equals("none") ? (collect ? "type headers over the budget" : beyond) : null);
                    } else if (d.isField()) {
                        String owner = d.asField().declaringType().getQualifiedName();
                        Node n = d.asField().toAst().orElse(null);
                        if (n instanceof VariableDeclarator) {
                            n = n.getParentNode().orElse(null);
                        }
                        boolean inProject = n instanceof FieldDeclaration;
                        boolean isConstant = inProject && constantDeclaration(e) != null;
                        String level;
                        String reason = null;
                        if (!inProject) {
                            level = "none";
                            reason = "library";
                        } else if (isConstant) {
                            level = constantNames.contains(name) ? "full" : "none";
                            reason = level.equals("full") ? null : !collect ? beyond
                                    : constants.size() >= MAX_CONSTANTS ? "constants over the budget" : "not collected";
                        } else {
                            // other project fields (superclass, other object) are given with their declaration
                            boolean own = type.getFullyQualifiedName().map(owner::equals).orElse(false);
                            boolean known = own || inheritedNames.contains(name) || otherFields.containsKey(owner + "." + name);
                            if (!known && collect) {
                                JsonObject o = new JsonObject();
                                o.addProperty("name", name);
                                o.addProperty("declaration", declarationOf((FieldDeclaration) n, name));
                                o.addProperty("declared_in", owner);
                                otherFields.put(owner + "." + name, o);
                            }
                            level = known || collect ? "full" : "none";
                            reason = level.equals("full") ? null : beyond;
                        }
                        reference(references, seenReferences, where, isConstant ? "constant" : "field", name, line, true,
                                owner + "." + name, inProject, level, reason);
                    }
                    // parameters and locals are skipped
                } catch (RuntimeException | StackOverflowError ex) {
                    // a class or package name in front of a member, e.g. Character.UnicodeBlock.of(c)
                    boolean partOfResolved = e instanceof FieldAccessExpr && isArrayLength((FieldAccessExpr) e);
                    Node inner = e;
                    for (Node outer = e.getParentNode().orElse(null); !partOfResolved && outer != null;
                            inner = outer, outer = outer.getParentNode().orElse(null)) {
                        if (outer instanceof MethodCallExpr && ((MethodCallExpr) outer).getScope().orElse(null) == inner) {
                            partOfResolved = qualifiedSignature(outer) != null;
                        } else if (outer instanceof FieldAccessExpr && ((FieldAccessExpr) outer).getScope() == inner) {
                            partOfResolved = resolvesAsValue((FieldAccessExpr) outer);
                        } else {
                            break;
                        }
                    }
                    if (!partOfResolved) {
                        reference(references, seenReferences, where, "name", name, line, false, null, null, "none", "unresolved");
                    }
                }
            }
            for (ClassOrInterfaceType t : scope.findAll(ClassOrInterfaceType.class)) {
                int line = t.getBegin().get().line;
                try {
                    ResolvedType rt = t.resolve();
                    if (!rt.isReferenceType()) {
                        continue;       // a type variable
                    }
                    String qn = rt.asReferenceType().getQualifiedName();
                    Node ast = rt.asReferenceType().getTypeDeclaration().flatMap(x -> x.toAst()).orElse(null);
                    String level = ast == null ? "none" : typeLevel(qn, ast, fullTypes, headers, collect);
                    reference(references, seenReferences, where, "type", t.getNameAsString(), line, true, qn, ast != null, level,
                            ast == null ? "library" : level.equals("none") ? (collect ? "type headers over the budget" : beyond) : null);
                } catch (RuntimeException | StackOverflowError ex) {
                    boolean scopeOfType = t.getParentNode().filter(p -> p instanceof ClassOrInterfaceType).isPresent();
                    if (!scopeOfType) {
                        reference(references, seenReferences, where, "type", t.getNameAsString(), line, false, null, null, "none", "unresolved");
                    }
                }
            }
        }
        JsonArray typeHeaders = new JsonArray();
        headers.values().forEach(typeHeaders::add);
        out.add("type_headers", typeHeaders);
        JsonArray fieldsElsewhere = new JsonArray();
        otherFields.values().forEach(fieldsElsewhere::add);
        out.add("other_fields", fieldsElsewhere);
        out.add("references", references);

        // call sites
        List<JsonObject> resolvedSites = new ArrayList<>();
        List<JsonObject> unresolvedSites = new ArrayList<>();
        JsonArray constructions = new JsonArray();
        boolean wantConstructions = !wantConstructor && !(focal instanceof MethodDeclaration && ((MethodDeclaration) focal).isStatic());
        int otherOverloads = 0;
        JsonArray allSites = new JsonArray();          // every name match and what was decided, for checking
        String needle = wantConstructor ? simpleClass : method;
        List<Path> files;
        if (allFiles == null) {
            try (Stream<Path> walk = Files.walk(root)) {
                allFiles = walk.filter(p -> p.toString().endsWith(".java")).sorted().collect(Collectors.toList());
            }
        }
        files = new ArrayList<>(allFiles);
        files.remove(file);
        files.add(0, file);     // callers of the same class first
        for (Path p : files) {
            String t = read(p);
            boolean mayConstruct = wantConstructions && constructions.size() < MAX_CONSTRUCTIONS
                    && !p.equals(file) && t.contains("new " + simpleClass + "(");
            if (!t.contains(needle) && !mayConstruct) {
                continue;
            }
            CompilationUnit other = parse(p);
            if (other == null) {
                continue;
            }
            String[] otherLines = t.split("\n", -1);
            if (mayConstruct) {
                // how production code creates objects of the class (examples for the test setup)
                for (ObjectCreationExpr e : other.findAll(ObjectCreationExpr.class)) {
                    if (constructions.size() >= MAX_CONSTRUCTIONS || !e.getType().getNameAsString().equals(simpleClass)) {
                        continue;
                    }
                    Node shown = e.findAncestor(Statement.class).map(s -> (Node) s).orElse(e);
                    int from = shown.getBegin().get().line;
                    JsonObject o = new JsonObject();
                    o.addProperty("file", root.relativize(p).toString().replace('\\', '/'));
                    o.addProperty("line", e.getBegin().get().line);
                    o.addProperty("snippet", slice(otherLines, from, Math.min(shown.getEnd().get().line, from + 5)));
                    constructions.add(o);
                }
            }
            if (!t.contains(needle)) {
                continue;
            }
            List<Node> sites = new ArrayList<>();
            if (wantConstructor) {
                for (ObjectCreationExpr e : other.findAll(ObjectCreationExpr.class)) {
                    if (e.getType().getNameAsString().equals(simpleClass) && argumentsFit(focal, e.getArguments().size())) {
                        sites.add(e);
                    }
                }
            } else {
                for (MethodCallExpr e : other.findAll(MethodCallExpr.class)) {
                    if (e.getNameAsString().equals(method) && argumentsFit(focal, e.getArguments().size())) {
                        sites.add(e);
                    }
                }
            }
            for (Node site : sites) {
                Optional<CallableDeclaration> enclosing = site.findAncestor(CallableDeclaration.class);
                if (enclosing.isPresent() && enclosing.get() == focal) {
                    continue;   // recursion inside the focal method is not a caller
                }
                String target = qualifiedSignature(site);
                boolean resolved = target != null && focalSignature != null;
                // super.m() never reaches the focal method
                boolean superCall = site instanceof MethodCallExpr && ((MethodCallExpr) site).getScope()
                        .filter(x -> x instanceof SuperExpr).isPresent();
                String throughSuper = resolved && !superCall ? superSignatures.get(target) : null;
                // skip unresolved calls on an unrelated type, e.g. "".equals(x)
                String unrelated = resolved || !(site instanceof MethodCallExpr) ? null
                        : unrelatedScope((MethodCallExpr) site, focalTypeDeclaration(type));
                // line of the name, not of the start of the chain
                int siteLine = site instanceof MethodCallExpr
                        ? ((MethodCallExpr) site).getName().getBegin().get().line : site.getBegin().get().line;
                JsonObject siteRecord = new JsonObject();
                siteRecord.addProperty("file", root.relativize(p).toString().replace('\\', '/'));
                siteRecord.addProperty("line", siteLine);
                siteRecord.addProperty("target", unrelated != null ? "method of " + unrelated : target);
                siteRecord.addProperty("decision", unrelated != null ? "other"
                        : !resolved ? "unresolved" : target.equals(focalSignature) ? "focal"
                        : throughSuper != null ? "through_super" : "other");
                if (allSites.size() < MAX_CALL_SITES) {
                    allSites.add(siteRecord);
                }
                if (unrelated != null || resolved && !target.equals(focalSignature) && throughSuper == null) {
                    otherOverloads++;
                    continue;   // a call to another method of the same name
                }
                JsonObject o = new JsonObject();
                o.addProperty("file", root.relativize(p).toString().replace('\\', '/'));
                o.addProperty("line", siteLine);
                o.addProperty("enclosing", enclosing.map(e -> e.getDeclarationAsString(false, false, false)).orElse(""));
                o.addProperty("snippet", snippet(otherLines, site, enclosing.orElse(null)));
                o.addProperty("usage", usage(site));
                o.add("in_try", catches(site));
                o.addProperty("same_class", p.equals(file));
                o.addProperty("resolved", resolved);
                if (throughSuper != null) {
                    o.addProperty("through_super_type", throughSuper);   // may also reach other implementations
                }
                (resolved ? resolvedSites : unresolvedSites).add(o);
            }
        }
        JsonArray callers = new JsonArray();
        for (JsonObject o : resolvedSites) {
            if (callers.size() < maxCallers) {
                callers.add(o);
            }
        }
        for (JsonObject o : unresolvedSites) {
            if (callers.size() < maxCallers) {
                callers.add(o);
            }
        }
        out.add("construction_examples", constructions);
        out.add("callers", callers);
        out.addProperty("callers_total", resolvedSites.size() + unresolvedSites.size());
        out.addProperty("callers_resolved", resolvedSites.size());
        out.addProperty("callers_unresolved", unresolvedSites.size());
        out.addProperty("calls_to_other_overloads", otherOverloads);
        out.add("call_sites", allSites);
        out.addProperty("truncated", resolvedSites.size() + unresolvedSites.size() > callers.size());
        return out;
    }

    private static void setUpParsers(String classpath) {
        CombinedTypeSolver solver = new CombinedTypeSolver();
        solver.add(new ReflectionTypeSolver());
        solver.add(new JavaParserTypeSolver(root, new ParserConfiguration().setLanguageLevel(LanguageLevel.JAVA_11)));
        for (String entry : classpath.split(":")) {
            if (entry.endsWith(".jar") && Files.isRegularFile(Paths.get(entry))) {
                try {
                    solver.add(new JarTypeSolver(Paths.get(entry)));
                } catch (IOException | RuntimeException e) {
                    // an unreadable jar only leaves some calls unresolved
                }
            }
        }
        JavaSymbolSolver symbols = new JavaSymbolSolver(solver);
        parserNew = new JavaParser(new ParserConfiguration().setLanguageLevel(LanguageLevel.JAVA_11).setSymbolResolver(symbols));
        // old sources may use "enum" or "assert" as identifiers
        parserOld = new JavaParser(new ParserConfiguration().setLanguageLevel(LanguageLevel.JAVA_1_4).setSymbolResolver(symbols));
    }

    private static CompilationUnit parse(Path p) throws IOException {
        if (!parsed.containsKey(p)) {
            CompilationUnit cu = null;
            String text = read(p);
            for (JavaParser parser : new JavaParser[]{parserNew, parserOld}) {
                ParseResult<CompilationUnit> r = parser.parse(text);
                if (r.isSuccessful() && r.getResult().isPresent()) {
                    cu = r.getResult().get();
                    break;
                }
            }
            parsed.put(p, Optional.ofNullable(cu));
        }
        return parsed.get(p).orElse(null);
    }

    private static String read(Path p) throws IOException {
        if (!texts.containsKey(p)) {
            byte[] bytes = Files.readAllBytes(p);
            String text;
            try {
                text = StandardCharsets.UTF_8.newDecoder().onMalformedInput(CodingErrorAction.REPORT)
                        .onUnmappableCharacter(CodingErrorAction.REPORT).decode(ByteBuffer.wrap(bytes)).toString();
            } catch (CharacterCodingException e) {
                text = new String(bytes, StandardCharsets.ISO_8859_1);
            }
            texts.put(p, text);
        }
        return texts.get(p);
    }

    private static TypeDeclaration<?> findType(CompilationUnit cu, String simpleName) {
        for (TypeDeclaration<?> t : cu.findAll(TypeDeclaration.class)) {
            if (t.getNameAsString().equals(simpleName)) {
                return t;
            }
        }
        return null;
    }

    // class created by new X(...), also for new Outer.Inner()
    private static TypeDeclaration<?> createdType(CompilationUnit cu, Path file, ObjectCreationExpr creation)
            throws IOException {
        ClassOrInterfaceType t = creation.getType();
        String name = t.getNameAsString();
        TypeDeclaration<?> found = null;
        if (!t.getScope().isPresent()) {
            found = findType(cu, name);
            if (found == null) {
                Path createdFile = locate(cu, file, name);
                CompilationUnit createdCu = createdFile == null ? null : parse(createdFile);
                found = createdCu == null ? null : findType(createdCu, name);
            }
        } else {
            String outer = t.getScope().get().getNameAsString();
            TypeDeclaration<?> outerType = findType(cu, outer);
            if (outerType == null) {
                Path outerFile = locate(cu, file, outer);
                CompilationUnit outerCu = outerFile == null ? null : parse(outerFile);
                outerType = outerCu == null ? null : findType(outerCu, outer);
            }
            found = outerType == null ? null : findType(outerType, name);
        }
        if (found != null) {
            return found;
        }
        try {
            Optional<?> ast = t.resolve().asReferenceType().getTypeDeclaration().flatMap(d -> d.toAst());
            if (ast.isPresent() && ast.get() instanceof TypeDeclaration) {
                return (TypeDeclaration<?>) ast.get();
            }
        } catch (RuntimeException | StackOverflowError e) {
            // a library class has no project source
        }
        return null;
    }

    private static final Map<TypeDeclaration<?>, Optional<ResolvedReferenceTypeDeclaration>> RESOLVED_TYPES = new HashMap<>();

    private static ResolvedReferenceTypeDeclaration focalTypeDeclaration(TypeDeclaration<?> type) {
        return RESOLVED_TYPES.computeIfAbsent(type, t -> {
            try {
                return Optional.of(t.resolve());
            } catch (RuntimeException | StackOverflowError e) {
                return Optional.empty();
            }
        }).orElse(null);
    }

    // type of the receiver if it is known and unrelated to the focal class, otherwise null
    private static String unrelatedScope(MethodCallExpr call, ResolvedReferenceTypeDeclaration focalType) {
        if (focalType == null || !call.getScope().isPresent()) {
            return null;
        }
        try {
            ResolvedType t = call.getScope().get().calculateResolvedType();
            if (!t.isReferenceType()) {
                return null;
            }
            Optional<ResolvedReferenceTypeDeclaration> d = t.asReferenceType().getTypeDeclaration();
            if (!d.isPresent() || d.get().getQualifiedName().equals(focalType.getQualifiedName())) {
                return null;
            }
            if (focalType.isAssignableBy(d.get()) || d.get().isAssignableBy(focalType)) {
                return null;
            }
            return d.get().getQualifiedName();
        } catch (RuntimeException | StackOverflowError e) {
            return null;
        }
    }

    // declared static, or an enum, interface or record
    private static boolean staticType(TypeDeclaration<?> t) {
        if (t instanceof ClassOrInterfaceDeclaration) {
            ClassOrInterfaceDeclaration c = (ClassOrInterfaceDeclaration) t;
            return c.isStatic() || c.isInterface();
        }
        return true;
    }

    private static TypeDeclaration<?> findType(TypeDeclaration<?> outer, String simpleName) {
        for (TypeDeclaration<?> t : outer.findAll(TypeDeclaration.class)) {
            if (t != outer && t.getNameAsString().equals(simpleName)) {
                return t;
            }
        }
        return null;
    }

    // varargs takes any number
    private static boolean argumentsFit(CallableDeclaration<?> c, int arguments) {
        int n = c.getParameters().size();
        boolean varArgs = n > 0 && c.getParameter(n - 1).isVarArgs();
        return varArgs ? arguments >= n - 1 : arguments == n;
    }

    // file of a type named in the focal file: single-type import, on-demand import, or same package
    private static Path locate(CompilationUnit cu, Path focalFile, String simpleName) {
        for (ImportDeclaration imp : cu.getImports()) {
            if (imp.isStatic()) {
                continue;
            }
            String name = imp.getNameAsString();
            Path candidate = imp.isAsterisk()
                    ? root.resolve(name.replace('.', '/')).resolve(simpleName + ".java")
                    : (name.endsWith("." + simpleName) ? root.resolve(name.replace('.', '/') + ".java") : null);
            if (candidate != null && Files.isRegularFile(candidate)) {
                return candidate;
            }
        }
        Path same = focalFile.getParent().resolve(simpleName + ".java");
        return Files.isRegularFile(same) ? same : null;
    }

    private static String qualifiedSignature(Node node) {
        try {
            if (node instanceof MethodDeclaration) {
                return ((MethodDeclaration) node).resolve().getQualifiedSignature();
            }
            if (node instanceof ConstructorDeclaration) {
                return ((ConstructorDeclaration) node).resolve().getQualifiedSignature();
            }
            if (node instanceof MethodCallExpr) {
                return ((MethodCallExpr) node).resolve().getQualifiedSignature();
            }
            if (node instanceof ObjectCreationExpr) {
                return ((ObjectCreationExpr) node).resolve().getQualifiedSignature();
            }
        } catch (RuntimeException | StackOverflowError e) {
            return null;
        }
        return null;
    }

    // target of an unscoped or this. call; null if the overload cannot be resolved
    private static MethodDeclaration sameClassTarget(TypeDeclaration<?> type, MethodCallExpr call, Node focal) {
        boolean unscoped = !call.getScope().isPresent() || call.getScope().get().toString().equals("this");
        if (!unscoped) {
            return null;
        }
        List<MethodDeclaration> fit = new ArrayList<>();
        for (MethodDeclaration md : type.getMethods()) {
            if (md.getNameAsString().equals(call.getNameAsString()) && argumentsFit(md, call.getArguments().size())) {
                fit.add(md);
            }
        }
        if (fit.size() == 1) {
            return fit.get(0) == focal ? null : fit.get(0);
        }
        String target = fit.isEmpty() ? null : qualifiedSignature(call);
        if (target != null) {
            for (MethodDeclaration md : fit) {
                if (target.equals(qualifiedSignature(md))) {
                    return md == focal ? null : md;
                }
            }
        }
        return null;
    }

    // calls that do not change the object
    private static final Pattern QUERY = Pattern.compile(
            "(get|is|has|contains|size|length|equals|hashCode|toString|compareTo|indexOf|lastIndexOf|charAt|"
            + "iterator|keySet|values|entrySet|stream|clone|peek|first|last|substring|startsWith|endsWith|"
            + "matches|format|valueOf|subList|headMap|tailMap|subMap|ceiling|floor|higher|lower|copy|to).*");

    // locals and parameters are not fields unless written as this.name
    private static Set<String> fieldsTouched(Node node, Set<String> names, boolean writesOnly) {
        Set<String> locals = new LinkedHashSet<>();
        node.findAll(Parameter.class).forEach(p -> locals.add(p.getNameAsString()));
        node.findAll(VariableDeclarator.class).forEach(v -> locals.add(v.getNameAsString()));
        Set<String> found = new LinkedHashSet<>();
        if (writesOnly) {
            for (AssignExpr a : node.findAll(AssignExpr.class)) {
                addFieldName(a.getTarget(), names, locals, found);
            }
            for (MethodCallExpr call : node.findAll(MethodCallExpr.class)) {
                if (call.getScope().isPresent() && !QUERY.matcher(call.getNameAsString()).matches()) {
                    addFieldName(call.getScope().get(), names, locals, found);
                }
            }
            for (UnaryExpr u : node.findAll(UnaryExpr.class)) {
                String op = u.getOperator().asString();
                if (op.equals("++") || op.equals("--")) {
                    addFieldName(u.getExpression(), names, locals, found);
                }
            }
        } else {
            for (NameExpr n : node.findAll(NameExpr.class)) {
                addFieldName(n, names, locals, found);
            }
            for (FieldAccessExpr f : node.findAll(FieldAccessExpr.class)) {
                addFieldName(f, names, locals, found);
            }
        }
        return found;
    }

    private static void addFieldName(Node expr, Set<String> names, Set<String> locals, Set<String> found) {
        Node e = expr;
        while (e instanceof ArrayAccessExpr) {           // stack[i] = ... writes the field stack
            e = ((ArrayAccessExpr) e).getName();
        }
        if (e instanceof NameExpr) {
            String name = ((NameExpr) e).getNameAsString();
            if (names.contains(name) && !locals.contains(name)) {
                found.add(name);
            }
        } else if (e instanceof FieldAccessExpr && ((FieldAccessExpr) e).getScope().toString().equals("this")) {
            String name = ((FieldAccessExpr) e).getNameAsString();
            if (names.contains(name)) {
                found.add(name);
            }
        }
    }

    private static int commonPrefix(String a, String b) {
        int n = 0;
        while (n < a.length() && n < b.length() && a.charAt(n) == b.charAt(n)) {
            n++;
        }
        return n;
    }

    private static String usage(Node site) {
        Node child = site;
        Node parent = site.getParentNode().orElse(null);
        boolean inExpression = false;
        for (int i = 0; i < 6 && parent != null; i++) {
            if (parent instanceof ExpressionStmt) {
                return inExpression ? "used in an expression statement" : "result not used";
            }
            if (parent instanceof VariableDeclarator) {
                return "stored in variable " + ((VariableDeclarator) parent).getNameAsString();
            }
            if (parent instanceof AssignExpr) {
                return "assigned to " + ((AssignExpr) parent).getTarget();
            }
            if (parent instanceof ReturnStmt) {
                return "returned by the calling method";
            }
            if (parent instanceof IfStmt && ((IfStmt) parent).getCondition() == child) {
                return "decides an if statement";
            }
            if (parent instanceof WhileStmt && ((WhileStmt) parent).getCondition() == child) {
                return "decides a loop";
            }
            if (parent instanceof DoStmt && ((DoStmt) parent).getCondition() == child) {
                return "decides a loop";
            }
            if (parent instanceof ForStmt && ((ForStmt) parent).getCompare().map(e -> e == site || e.isAncestorOf(site)).orElse(false)) {
                return "decides a loop";
            }
            if (parent instanceof ConditionalExpr && ((ConditionalExpr) parent).getCondition() == child) {
                return "decides a conditional expression";
            }
            if (parent instanceof MethodCallExpr) {
                MethodCallExpr m = (MethodCallExpr) parent;
                boolean receiver = m.getScope().isPresent() && m.getScope().get() == child;
                return (receiver ? "receiver of the call " : "argument of the call ") + m.getNameAsString() + "()";
            }
            if (parent instanceof ObjectCreationExpr) {
                return "argument of new " + ((ObjectCreationExpr) parent).getType().getNameAsString() + "()";
            }
            if (parent instanceof EnclosedExpr || parent instanceof CastExpr) {
                child = parent;
            } else if (parent instanceof UnaryExpr || parent instanceof BinaryExpr || parent instanceof InstanceOfExpr) {
                child = parent;
                inExpression = true;
            } else {
                break;
            }
            parent = parent.getParentNode().orElse(null);
        }
        return inExpression ? "used in an expression" : "other";
    }

    private static JsonArray catches(Node site) {
        JsonArray out = new JsonArray();
        Optional<TryStmt> t = site.findAncestor(TryStmt.class);
        if (t.isPresent() && t.get().getTryBlock().isAncestorOf(site)) {
            t.get().getCatchClauses().forEach(cc -> out.add(cc.getParameter().getType().asString()));
        }
        return out;
    }

    // the calling method, or a window around the call when the method is long
    private static String snippet(String[] lines, Node site, CallableDeclaration<?> enclosing) {
        int line = site.getBegin().get().line;
        int from = line;
        int to = site.getEnd().get().line;
        if (enclosing != null) {
            from = enclosing.getBegin().get().line;
            to = enclosing.getEnd().get().line;
            if (to - from + 1 > MAX_SNIPPET_LINES) {
                from = Math.max(from, line - SNIPPET_WINDOW);
                to = Math.min(to, line + SNIPPET_WINDOW);
            }
        }
        return slice(lines, from, to);
    }

    // a name that a nearer class declares again is a different field: leave it out
    private static Set<String> fieldsOf(List<TypeDeclaration<?>> lineage, int k, Set<String> names) {
        Set<String> out = new LinkedHashSet<>(names);
        for (TypeDeclaration<?> nearer : lineage.subList(0, k)) {
            nearer.getFields().forEach(fd -> fd.getVariables().forEach(v -> out.remove(v.getNameAsString())));
        }
        return out;
    }

    // the solver's node comes from its own parse, where names cannot be resolved; add the same node of our parse
    @SuppressWarnings("rawtypes")
    private static void addOwnParse(List<Node> nodes, CallableDeclaration<?> declaration) {
        try {
            Path path = declaration.findCompilationUnit().flatMap(CompilationUnit::getStorage)
                    .map(st -> st.getPath()).orElse(null);
            if (path == null) {
                return;
            }
            int line = declaration.getBegin().get().line;
            for (Node node : parse(path).findAll(CallableDeclaration.class)) {
                CallableDeclaration<?> c = (CallableDeclaration<?>) node;
                if (c.getBegin().get().line == line && c.getNameAsString().equals(declaration.getNameAsString())) {
                    nodes.add(c);
                    return;
                }
            }
        } catch (IOException | RuntimeException e) {
            // then the references of this source are not recorded
        }
    }

    private static <T extends Node> List<T> allOf(List<Node> reachedNodes, Class<T> nodeClass) {
        List<T> out = new ArrayList<>();
        for (Node node : reachedNodes) {
            out.addAll(node.findAll(nodeClass));
        }
        return out;
    }

    private static void reference(JsonArray references, Set<String> seen, String where, String kind, String name, int line,
                                  boolean resolved, String declaration, Boolean inProject, String provided, String reason) {
        if (!seen.add(kind + "|" + (declaration != null ? declaration : name))) {
            return;
        }
        JsonObject o = new JsonObject();
        o.addProperty("kind", kind);
        o.addProperty("name", name);
        o.addProperty("line", line);
        o.addProperty("in", where);
        o.addProperty("resolved", resolved);
        o.addProperty("declaration", declaration);
        o.addProperty("in_project", inProject);
        o.addProperty("provided", provided);
        o.addProperty("reason", reason);
        references.add(o);
    }

    // full: members are shown, partial: only the header
    private static String typeLevel(String qualifiedName, Node ast, Set<String> fullTypes, Map<String, JsonObject> headers,
                                    boolean collect) {
        if (fullTypes.contains(qualifiedName)) {
            return "full";
        }
        if (headers.containsKey(qualifiedName)) {
            return "partial";
        }
        if (!collect || !(ast instanceof TypeDeclaration) || headers.size() >= MAX_TYPE_HEADERS) {
            return "none";
        }
        TypeDeclaration<?> header = ((TypeDeclaration<?>) ast).clone();
        header.getMembers().clear();
        header.getAnnotations().clear();
        header.removeComment();
        JsonObject o = new JsonObject();
        o.addProperty("name", qualifiedName);
        o.addProperty("declaration", oneLine(header.toString()));
        headers.put(qualifiedName, o);
        return "partial";
    }

    private static boolean resolvesAsValue(FieldAccessExpr e) {
        try {
            e.resolve();
            return true;
        } catch (RuntimeException | StackOverflowError ex) {
            return false;
        }
    }

    private static boolean isArrayLength(FieldAccessExpr e) {
        try {
            return e.getNameAsString().equals("length") && e.getScope().calculateResolvedType().isArray();
        } catch (RuntimeException | StackOverflowError ex) {
            return false;
        }
    }

    private static FieldDeclaration constantDeclaration(Expression reference) {
        try {
            ResolvedValueDeclaration d = reference instanceof NameExpr
                    ? ((NameExpr) reference).resolve() : ((FieldAccessExpr) reference).resolve();
            if (!d.isField()) {
                return null;
            }
            Node n = d.asField().toAst().orElse(null);
            if (n instanceof VariableDeclarator) {
                n = n.getParentNode().orElse(null);
            }
            if (!(n instanceof FieldDeclaration)) {
                return null;        // a field of a library class has no source in the project
            }
            FieldDeclaration fd = (FieldDeclaration) n;
            boolean ofInterface = fd.getParentNode().filter(p -> p instanceof ClassOrInterfaceDeclaration
                    && ((ClassOrInterfaceDeclaration) p).isInterface()).isPresent();
            return ofInterface || fd.isStatic() && fd.isFinal() ? fd : null;
        } catch (RuntimeException | StackOverflowError e) {
            return null;
        }
    }

    // int A = 1, B = 2; -> only the asked one
    private static String declarationOf(FieldDeclaration fd, String name) {
        if (fd.getVariables().size() > 1) {
            for (VariableDeclarator v : fd.getVariables()) {
                if (v.getNameAsString().equals(name)) {
                    String modifiers = fd.getModifiers().stream().map(m -> m.getKeyword().asString())
                            .collect(Collectors.joining(" "));
                    return oneLine((modifiers.isEmpty() ? "" : modifiers + " ") + v.getType().asString() + " " + v + ";");
                }
            }
        }
        return oneLine(fd.toString());
    }

    private static JsonObject constant(String name, FieldDeclaration fd, String from) {
        JsonObject o = new JsonObject();
        o.addProperty("name", name);
        o.addProperty("declaration", declarationOf(fd, name));
        o.addProperty("from", from);
        // static blocks that fill the constant
        StringBuilder blocks = new StringBuilder();
        fd.findAncestor(TypeDeclaration.class).ifPresent(owner -> {
            for (Object member : owner.getMembers()) {
                if (member instanceof InitializerDeclaration
                        && ((InitializerDeclaration) member).isStatic()
                        && !fieldsTouched((Node) member, Set.of(name), true).isEmpty()) {
                    Node block = (Node) member;
                    blocks.append(blocks.length() > 0 ? "\n" : "")
                            .append(block.getTokenRange().map(Object::toString).orElse(block.toString()));
                }
            }
        });
        if (blocks.length() > 0) {
            o.addProperty("static_initializer", blocks.toString());
        }
        return o;
    }

    private static String kindOf(TypeDeclaration<?> type) {
        if (type instanceof ClassOrInterfaceDeclaration) {
            ClassOrInterfaceDeclaration c = (ClassOrInterfaceDeclaration) type;
            return c.isInterface() ? "interface" : (c.isAbstract() ? "abstract class" : "class");
        }
        return type.getClass().getSimpleName().replace("Declaration", "").toLowerCase();
    }

    // simple names without generics, e.g. Map, String[], Object...
    private static List<String> erasedTypes(CallableDeclaration<?> c) {
        List<String> names = new ArrayList<>();
        for (Parameter p : c.getParameters()) {
            names.add(erase(p.getType().asString()) + (p.isVarArgs() ? "..." : ""));
        }
        return names;
    }

    private static final Map<String, String> PRIMITIVES = Map.of(
            "Boolean", "boolean", "Integer", "int", "Long", "long", "Double", "double",
            "Float", "float", "Character", "char", "Short", "short", "Byte", "byte");

    static String unbox(String type) {
        for (Map.Entry<String, String> e : PRIMITIVES.entrySet()) {
            if (type.equals(e.getKey()) || type.startsWith(e.getKey() + "[") || type.startsWith(e.getKey() + "...")) {
                return e.getValue() + type.substring(e.getKey().length());
            }
        }
        return type;
    }

    static String erase(String type) {
        String t = type;
        while (t.contains("<")) {
            String next = t.replaceAll("<[^<>]*>", "");
            if (next.equals(t)) {
                break;
            }
            t = next;
        }
        t = t.replaceAll("@\\w+\\s*", "").trim();
        String suffix = "";
        while (t.endsWith("[]")) {
            suffix += "[]";
            t = t.substring(0, t.length() - 2).trim();
        }
        int dot = t.lastIndexOf('.');
        return (dot >= 0 ? t.substring(dot + 1) : t) + suffix;
    }

    private static String elementType(String erased) {
        String t = erased;
        while (t.endsWith("[]")) {
            t = t.substring(0, t.length() - 2);
        }
        return t;
    }

    private static String slice(String[] lines, int from, int to) {
        StringBuilder sb = new StringBuilder();
        for (int i = from; i <= to && i <= lines.length; i++) {
            String line = lines[i - 1];
            sb.append(line.endsWith("\r") ? line.substring(0, line.length() - 1) : line);
            if (i < to) {
                sb.append('\n');
            }
        }
        return sb.toString();
    }

    private static String oneLine(String s) {
        return s.replaceAll("(?s)/\\*.*?\\*/", "").replaceAll("//[^\\n]*", "").replaceAll("\\s+", " ").trim();
    }

    private static void fail(String message) {
        throw new ExtractionError(message);
    }
}
