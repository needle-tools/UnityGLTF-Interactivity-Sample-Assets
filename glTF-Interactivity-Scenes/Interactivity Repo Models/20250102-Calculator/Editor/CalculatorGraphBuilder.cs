using System;
using System.Collections.Generic;
using System.Linq;
using Unity.VisualScripting;
using UnityEditor;
using UnityEngine;

namespace Calculator.Editor
{
    /// <summary>
    /// Generates the calculator's Visual Scripting logic: one subgraph asset per job (Subgraphs/*.asset)
    /// and the embedded main graph on "calculator" that wires the keys to them.
    ///
    /// State lives in Object variables on "calculator". The glTF exporter inlines every subgraph use
    /// and gives each copy its own graph variables, so shared state can't be graph variables.
    ///
    ///   entry      number being typed            acc        running result
    ///   op         pending operator (0 none, 1 +, 2 -, 3 *, 4 /)
    ///   typing     a number is being typed        error      division by zero / overflow
    ///   display    value to show                  dispScaled / dispDecimals / dispNeg: display formatted
    ///                                                        by Calc_Format, read by Calc_DisplayDigit
    ///
    /// The display is refreshed by the "Refresh" custom event (one handler, not one subgraph copy per caller).
    /// Values are re-evaluated on every read, so a value is always stored before the variables it
    /// depends on are overwritten (e.g. display = entry * 10 + digit, then entry = display).
    /// </summary>
    public static class CalculatorGraphBuilder
    {
        public const string SubgraphFolder = "Packages/com.needle.gltf-interactivity-scenes/Interactivity Repo Models/20250102-Calculator/Subgraphs";

        public const int MaxDigits = 6;
        const float MaxEntry = 1000000f;            // entries have at most MaxDigits digits
        const float Overflow = 999999.5f;           // results that would round to 7 digits
        const string RefreshEvent = "Refresh";
        const float PressDepth = 0.012f;
        const float PressSeconds = 0.1f;

        public const int OpNone = 0, OpAdd = 1, OpSubtract = 2, OpMultiply = 3, OpDivide = 4;

        // Keys are found by the label printed on them, not by node name: in calculator.glb the nodes
        // "Button clear" and "Button Zero" are swapped ("Button clear" shows the 0).
        static readonly (string label, int digit)[] DigitKeys =
        {
            ("0", 0), ("1", 1), ("2", 2), ("3", 3), ("4", 4), ("5", 5), ("6", 6), ("7", 7), ("8", 8), ("9", 9),
        };

        static readonly (string label, int op)[] OperatorKeys =
        {
            ("+", OpAdd), ("-", OpSubtract), ("x", OpMultiply), ("/", OpDivide), ("=", OpNone),
        };

        const string ClearKey = "C";

        // "Error", right aligned: slot 0 is the rightmost digit.
        static readonly int[] ErrorCells =
        {
            CalculatorSceneBuilder.CellR, CalculatorSceneBuilder.CellO, CalculatorSceneBuilder.CellR,
            CalculatorSceneBuilder.CellR, CalculatorSceneBuilder.CellE,
            CalculatorSceneBuilder.CellBlank, CalculatorSceneBuilder.CellBlank,
        };

        static readonly (string name, object value)[] StateVariables =
        {
            ("entry", 0f), ("acc", 0f), ("op", 0), ("typing", false), ("error", false),
            ("display", 0f), ("dispScaled", 0f), ("dispDecimals", 0f), ("dispNeg", false),
        };

        class Subgraphs
        {
            public ScriptGraphAsset format, displayDigit, digit, op, evaluate, clear, press;
        }

        public static void Build(GameObject calculator, IList<Transform> digits)
        {
            CalculatorSceneBuilderUtil.EnsureFolder(SubgraphFolder);

            // Detach the old graph while the subgraph assets it was instantiated with are still intact:
            // replacing them first makes VS fail to stop the old instance (GraphPointerException).
            var machine = calculator.GetComponent<ScriptMachine>() ?? calculator.AddComponent<ScriptMachine>();
            machine.nest.SwitchToEmbed(new FlowGraph());

            var s = new Subgraphs();
            s.format = SaveSubgraph("Calc_Format", BuildFormat());
            s.displayDigit = SaveSubgraph("Calc_DisplayDigit", BuildDisplayDigit());
            s.evaluate = SaveSubgraph("Calc_Evaluate", BuildEvaluate());
            s.digit = SaveSubgraph("Calc_Digit", BuildDigit());
            s.op = SaveSubgraph("Calc_Operator", BuildOperator(s.evaluate));
            s.clear = SaveSubgraph("Calc_Clear", BuildClear());
            s.press = SaveSubgraph("Calc_PressFeedback", BuildPressFeedback());
            AssetDatabase.SaveAssets();

            DeclareVariables(calculator);

            machine.nest.SwitchToEmbed(BuildMain(calculator.transform, digits, s));
            EditorUtility.SetDirty(machine);
        }

        static void DeclareVariables(GameObject calculator)
        {
            var variables = calculator.GetComponent<Variables>() ?? calculator.AddComponent<Variables>();
            variables.declarations.Clear();
            foreach (var (name, value) in StateVariables)
            {
                variables.declarations.Set(name, value);
                // VS resolves the handle with Type.GetType: it needs the assembly qualified name.
                variables.declarations.GetDeclaration(name).typeHandle = new SerializableType(value.GetType().AssemblyQualifiedName);
            }
            EditorUtility.SetDirty(variables);
        }

        #region Main graph

        static FlowGraph BuildMain(Transform calculator, IList<Transform> digits, Subgraphs s)
        {
            var g = new G();

            // Start: clear (which also draws the display).
            var start = g.Add(new Start());
            G.Flow(start.trigger, g.Subgraph(s.clear).controlInputs["enter"]);

            // Refresh: format the display value once, then draw every digit.
            var refresh = g.CustomEventHandler(RefreshEvent);
            var format = g.Subgraph(s.format);
            G.Flow(refresh.trigger, format.controlInputs["enter"]);
            var digitInputs = new List<ControlInput>();
            for (int i = 0; i < digits.Count; i++)
            {
                var unit = g.Subgraph(s.displayDigit);
                G.Value(g.Literal(digits[i].GetComponent<MeshRenderer>().sharedMaterial), unit.valueInputs["material"]);
                G.Value(g.F(i), unit.valueInputs["slot"]);
                G.Value(g.F(i < ErrorCells.Length ? ErrorCells[i] : CalculatorSceneBuilder.CellBlank), unit.valueInputs["errorCell"]);
                digitInputs.Add(unit.controlInputs["enter"]);
            }
            g.FanOut(format.controlOutputs["exit"], digitInputs);

            // Keys: press feedback first (it waits, so it runs as a coroutine), then the action.
            var keys = CalculatorSceneBuilder.KeysByLabel(calculator);
            Transform Key(string label) => keys.TryGetValue(label, out var key)
                ? key
                : throw new InvalidOperationException($"CalculatorGraphBuilder: no key labelled '{label}'");

            foreach (var (label, digit) in DigitKeys)
            {
                var action = g.Subgraph(s.digit);
                G.Value(g.F(digit), action.valueInputs["digit"]);
                KeyHandler(g, Key(label), s, action.controlInputs["enter"]);
            }

            foreach (var (label, op) in OperatorKeys)
            {
                var action = g.Subgraph(s.op);
                G.Value(g.I(op), action.valueInputs["operator"]);
                KeyHandler(g, Key(label), s, action.controlInputs["enter"]);
            }

            KeyHandler(g, Key(ClearKey), s, g.Subgraph(s.clear).controlInputs["enter"]);

            g.Layout();
            return g.graph;
        }

        static void KeyHandler(G g, Transform key, Subgraphs s, ControlInput action)
        {
            var click = g.Add(new OnPointerClick { coroutine = true });
            click.target.SetDefaultValue(key.gameObject);

            var press = g.Subgraph(s.press);
            G.Value(g.Literal(key), press.valueInputs["key"]);
            g.FanOut(click.trigger, new List<ControlInput> { action, press.controlInputs["enter"] });
        }

        #endregion

        #region Subgraphs

        /// <summary>
        /// display -> dispScaled (integer, at most 6 digits), dispDecimals, dispNeg.
        /// Uses as many decimals as fit into 6 digits, rounds, then drops trailing zeros.
        /// </summary>
        static FlowGraph BuildFormat()
        {
            var g = new G();
            var input = g.Input(control: true, values: new (string, Type)[0]);
            var exit = g.Output(control: true);

            var display = g.Get("display");
            var a = g.Abs(display);

            // integer digits: 1 + (a >= 10) + (a >= 100) + ...
            var n = g.F(1f);
            for (int j = 1; j < MaxDigits; j++)
                n = g.Sum(n, g.Select(g.Ge(a, g.F(Mathf.Pow(10, j))), g.F(1f), g.F(0f)));

            var kMax = g.Sub(g.F(MaxDigits), n);
            var s0 = g.Round(g.Mul(a, g.Pow10(kMax)));
            // 9.9999996 rounds up to 1000000: one decimal less
            var carry = g.Ge(s0, g.F(MaxEntry));
            var s1 = g.Select(carry, g.Div(s0, g.F(10f)), s0);
            var k1 = g.Select(carry, g.Sub(kMax, g.F(1f)), kMax);

            // trailing zeros: (s1 % 10 == 0) + (s1 % 100 == 0) + ...
            var tz = g.F(0f);
            for (int j = 1; j < MaxDigits; j++)
                tz = g.Sum(tz, g.Select(g.Eq(g.Mod(s1, g.F(Mathf.Pow(10, j))), g.F(0f)), g.F(1f), g.F(0f)));

            var k = g.Sub(k1, g.Min(tz, k1));
            var scaled = g.Round(g.Div(s1, g.Pow10(g.Sub(k1, k))));
            var negative = g.And(g.Lt(display, g.F(0f)), g.Gt(scaled, g.F(0f)));

            g.Chain(input.controlOutputs["enter"],
                g.Set("dispDecimals", k),
                g.Set("dispScaled", scaled),
                g.Set("dispNeg", negative),
                exit);
            g.Layout();
            return g.graph;
        }

        /// <summary>
        /// One display slot (0 = rightmost): a digit of dispScaled (with the decimal point if the slot is
        /// the last integer digit), the minus sign left of the number, blank, or its letter of "Error".
        /// </summary>
        static FlowGraph BuildDisplayDigit()
        {
            var g = new G();
            var input = g.Input(control: true, values: new[]
            {
                ("material", typeof(Material)), ("slot", typeof(float)), ("errorCell", typeof(float)),
            });

            var material = input.valueOutputs["material"];
            var slot = input.valueOutputs["slot"];
            var scaled = g.Get("dispScaled");
            var decimals = g.Get("dispDecimals");

            var isDigit = g.Or(g.Le(slot, decimals), g.Ge(scaled, g.Pow10(slot)));
            var previousSlot = g.Sub(slot, g.F(1f));
            var previousIsDigit = g.Or(g.Le(previousSlot, decimals), g.Ge(scaled, g.Pow10(previousSlot)));

            var digit = g.Mod(g.Floor(g.Div(scaled, g.Pow10(slot))), g.F(10f));
            var hasPoint = g.And(g.Gt(decimals, g.F(0f)), g.Eq(slot, decimals));
            var digitCell = g.Sum(digit, g.Select(hasPoint, g.F(CalculatorSceneBuilder.CellDotOffset), g.F(0f)));
            var otherCell = g.Select(g.And(g.Get("dispNeg"), previousIsDigit), g.F(CalculatorSceneBuilder.CellMinus), g.F(CalculatorSceneBuilder.CellBlank));
            var numberCell = g.Select(isDigit, digitCell, otherCell);
            var cell = g.Select(g.Get("error"), input.valueOutputs["errorCell"], numberCell);

            var offset = g.Vector2(g.Div(cell, g.F(CalculatorSceneBuilder.DisplayCells)), g.F(0f));
            var setOffset = g.Add(new InvokeMember(new Member(typeof(Material), nameof(Material.SetTextureOffset), new[] { typeof(string), typeof(Vector2) })));
            G.Value(material, setOffset.target);
            setOffset.inputParameters[0].SetDefaultValue("_MainTex");
            G.Value(offset, setOffset.inputParameters[1]);

            G.Flow(input.controlOutputs["enter"], setOffset.enter);
            g.Layout();
            return g.graph;
        }

        /// <summary>Digit key: appends the digit to the number being typed (a new number after an operator or "=").</summary>
        static FlowGraph BuildDigit()
        {
            var g = new G();
            var input = g.Input(control: true, values: new[] { ("digit", typeof(float)) });

            var current = g.Select(g.Get("typing"), g.Get("entry"), g.F(0f));
            var appended = g.Sum(g.Mul(current, g.F(10f)), input.valueOutputs["digit"]);
            var accept = g.And(g.Not(g.Get("error")), g.Lt(appended, g.F(MaxEntry)));

            var branch = g.If(accept);
            G.Flow(input.controlOutputs["enter"], branch.enter);
            g.Chain(branch.ifTrue,
                g.Set("display", appended),             // before entry changes: appended reads entry
                g.Set("entry", g.Get("display")),
                g.Set("typing", g.B(true)),
                g.TriggerRefresh());
            g.Layout();
            return g.graph;
        }

        /// <summary>
        /// Operator key (and "=" with operator 0): finishes the pending operation if a number was typed,
        /// then remembers the new operator and shows the result so far.
        /// </summary>
        static FlowGraph BuildOperator(ScriptGraphAsset evaluate)
        {
            var g = new G();
            var input = g.Input(control: true, values: new[] { ("operator", typeof(int)) });

            var notError = g.If(g.Not(g.Get("error")));
            G.Flow(input.controlOutputs["enter"], notError.enter);

            var typed = g.If(g.Get("typing"));
            G.Flow(typed.ifTrue, g.Subgraph(evaluate).controlInputs["enter"]);

            var finish = g.Chain(null,
                g.Set("op", input.valueOutputs["operator"]),
                g.Set("typing", g.B(false)),
                g.Set("display", g.Get("acc")),
                g.TriggerRefresh());

            g.FanOut(notError.ifTrue, new List<ControlInput> { typed.enter, finish });
            g.Layout();
            return g.graph;
        }

        /// <summary>acc = acc (op) entry. Division by zero and results above 6 digits set error.</summary>
        static FlowGraph BuildEvaluate()
        {
            var g = new G();
            var input = g.Input(control: true, values: new (string, Type)[0]);

            var acc = g.Get("acc");
            var entry = g.Get("entry");
            var op = g.GetInt("op");

            var result = g.SelectOnInt(op, new Dictionary<int, ValueOutput>
            {
                { OpNone, entry },
                { OpAdd, g.Sum(acc, entry) },
                { OpSubtract, g.Sub(acc, entry) },
                { OpMultiply, g.Mul(acc, entry) },
                { OpDivide, g.Div(acc, entry) },
            });

            var divisionByZero = g.And(g.EqInt(op, g.I(OpDivide)), g.Eq(entry, g.F(0f)));
            // written as "not below" so NaN and infinity count as overflow
            var overflow = g.Not(g.Lt(g.Abs(result), g.F(Overflow)));

            g.Chain(input.controlOutputs["enter"],
                g.Set("error", g.Or(divisionByZero, overflow)),
                g.Set("acc", g.Select(g.Get("error"), g.F(0f), result)));
            g.Layout();
            return g.graph;
        }

        static FlowGraph BuildClear()
        {
            var g = new G();
            var input = g.Input(control: true, values: new (string, Type)[0]);
            g.Chain(input.controlOutputs["enter"],
                g.Set("entry", g.F(0f)),
                g.Set("acc", g.F(0f)),
                g.Set("op", g.I(OpNone)),
                g.Set("typing", g.B(false)),
                g.Set("error", g.B(false)),
                g.Set("display", g.F(0f)),
                g.TriggerRefresh());
            g.Layout();
            return g.graph;
        }

        /// <summary>
        /// Moves the key down and back up. Relative moves on localPosition, so overlapping presses still
        /// end at the rest position. (Not Transform.Translate: it exports as world-matrix math, about
        /// 20 extra nodes per key.)
        /// </summary>
        static FlowGraph BuildPressFeedback()
        {
            var g = new G();
            var input = g.Input(control: true, values: new[] { ("key", typeof(Transform)) });
            var key = input.valueOutputs["key"];

            ControlInput Move(float y, out ControlOutput exit)
            {
                var get = g.Add(new GetMember(new Member(typeof(Transform), nameof(Transform.localPosition))));
                G.Value(key, get.target);
                var sum = g.Add(new Vector3Sum());
                G.Value(get.value, sum.multiInputs[0]);
                sum.multiInputs[1].SetDefaultValue(new Vector3(0f, y, 0f));
                var set = g.Add(new SetMember(new Member(typeof(Transform), nameof(Transform.localPosition))));
                G.Value(key, set.target);
                G.Value(sum.sum, set.input);
                exit = set.assigned;
                return set.assign;
            }

            var wait = g.Add(new WaitForSecondsUnit());
            wait.seconds.SetDefaultValue(PressSeconds);

            G.Flow(input.controlOutputs["enter"], Move(-PressDepth, out var down));
            G.Flow(down, wait.enter);
            G.Flow(wait.exit, Move(PressDepth, out _));
            g.Layout();
            return g.graph;
        }

        #endregion

        #region Assets

        static ScriptGraphAsset SaveSubgraph(string name, FlowGraph graph)
        {
            var path = $"{SubgraphFolder}/{name}.asset";
            var asset = AssetDatabase.LoadAssetAtPath<ScriptGraphAsset>(path);
            if (asset == null)
            {
                asset = ScriptableObject.CreateInstance<ScriptGraphAsset>();
                asset.graph = graph;
                AssetDatabase.CreateAsset(asset, path);
            }
            else
            {
                asset.graph = graph;
                EditorUtility.SetDirty(asset);
            }
            return asset;
        }

        #endregion

        /// <summary>Small helper that adds units, wires ports and lays the graph out.</summary>
        class G
        {
            public readonly FlowGraph graph = new FlowGraph();

            public T Add<T>(T unit) where T : IUnit
            {
                graph.units.Add(unit);
                return unit;
            }

            public static void Flow(ControlOutput from, ControlInput to) => from.ConnectToValid(to);

            public static void Value(ValueOutput from, ValueInput to)
            {
                if (!from.CanValidlyConnectTo(to))
                    throw new InvalidOperationException($"Cannot connect {from.unit}.{from.key} ({from.type}) to {to.unit}.{to.key} ({to.type})");
                from.ConnectToValid(to);
            }

            // --- subgraph ports ---

            public GraphInput Input(bool control, IEnumerable<(string key, Type type)> values)
            {
                if (control)
                    graph.controlInputDefinitions.Add(new ControlInputDefinition { key = "enter" });
                foreach (var (key, type) in values)
                    graph.valueInputDefinitions.Add(new ValueInputDefinition { key = key, type = type });
                return Add(new GraphInput());
            }

            public ControlInput Output(bool control)
            {
                if (control)
                    graph.controlOutputDefinitions.Add(new ControlOutputDefinition { key = "exit" });
                return Add(new GraphOutput()).controlInputs["exit"];
            }

            public SubgraphUnit Subgraph(ScriptGraphAsset asset) => Add(new SubgraphUnit(asset));

            // --- literals and variables ---

            public ValueOutput F(float value) => Add(new Literal(typeof(float), value)).output;
            public ValueOutput I(int value) => Add(new Literal(typeof(int), value)).output;
            public ValueOutput B(bool value) => Add(new Literal(typeof(bool), value)).output;
            public ValueOutput Literal(UnityEngine.Object value) => Add(new Literal(value.GetType(), value)).output;

            public ValueOutput Get(string name)
            {
                var unit = Add(new GetVariable { kind = VariableKind.Object });
                unit.name.SetDefaultValue(name);
                return unit.value;
            }

            public ValueOutput GetInt(string name) => Get(name);

            public ControlInput Set(string name, ValueOutput value)
            {
                var unit = Add(new SetVariable { kind = VariableKind.Object });
                unit.name.SetDefaultValue(name);
                Value(value, unit.input);
                return unit.assign;
            }

            public ControlInput TriggerRefresh()
            {
                var unit = Add(new TriggerCustomEvent());
                unit.name.SetDefaultValue(RefreshEvent);
                return unit.enter;
            }

            public CustomEvent CustomEventHandler(string name)
            {
                var unit = Add(new CustomEvent());
                unit.name.SetDefaultValue(name);
                return unit;
            }

            // --- math ---

            public ValueOutput Sum(ValueOutput a, ValueOutput b)
            {
                var unit = Add(new ScalarSum());
                Value(a, unit.multiInputs[0]);
                Value(b, unit.multiInputs[1]);
                return unit.sum;
            }

            public ValueOutput Sub(ValueOutput a, ValueOutput b)
            {
                var unit = Add(new ScalarSubtract());
                Value(a, unit.minuend);
                Value(b, unit.subtrahend);
                return unit.difference;
            }

            public ValueOutput Mul(ValueOutput a, ValueOutput b)
            {
                var unit = Add(new ScalarMultiply());
                Value(a, unit.a);
                Value(b, unit.b);
                return unit.product;
            }

            public ValueOutput Div(ValueOutput a, ValueOutput b)
            {
                var unit = Add(new ScalarDivide());
                Value(a, unit.dividend);
                Value(b, unit.divisor);
                return unit.quotient;
            }

            public ValueOutput Mod(ValueOutput a, ValueOutput b)
            {
                var unit = Add(new ScalarModulo());
                Value(a, unit.dividend);
                Value(b, unit.divisor);
                return unit.remainder;
            }

            public ValueOutput Abs(ValueOutput a)
            {
                var unit = Add(new ScalarAbsolute());
                Value(a, unit.input);
                return unit.output;
            }

            public ValueOutput Call(string method, params ValueOutput[] args)
            {
                var types = args.Select(_ => typeof(float)).ToArray();
                var unit = Add(new InvokeMember(new Member(typeof(Mathf), method, types)));
                for (int i = 0; i < args.Length; i++)
                    Value(args[i], unit.inputParameters[i]);
                return unit.result;
            }

            public ValueOutput Floor(ValueOutput a) => Call(nameof(Mathf.Floor), a);
            /// <summary>floor(x + 0.5): the same in Unity and glTF (Mathf.Round rounds half to even).</summary>
            public ValueOutput Round(ValueOutput a) => Floor(Sum(a, F(0.5f)));
            public ValueOutput Min(ValueOutput a, ValueOutput b) => Call(nameof(Mathf.Min), a, b);
            public ValueOutput Pow10(ValueOutput exponent) => Call(nameof(Mathf.Pow), F(10f), exponent);

            public ValueOutput Vector2(ValueOutput x, ValueOutput y)
            {
                var unit = Add(new InvokeMember(new Member(typeof(Vector2), ".ctor", new[] { typeof(float), typeof(float) })));
                Value(x, unit.inputParameters[0]);
                Value(y, unit.inputParameters[1]);
                return unit.result;
            }

            // --- logic ---

            ValueOutput Compare(BinaryComparisonUnit unit, ValueOutput a, ValueOutput b)
            {
                Add(unit);
                Value(a, unit.a);
                Value(b, unit.b);
                return unit.comparison;
            }

            public ValueOutput Lt(ValueOutput a, ValueOutput b) => Compare(new Less(), a, b);
            public ValueOutput Le(ValueOutput a, ValueOutput b) => Compare(new LessOrEqual(), a, b);
            public ValueOutput Gt(ValueOutput a, ValueOutput b) => Compare(new Greater(), a, b);
            public ValueOutput Ge(ValueOutput a, ValueOutput b) => Compare(new GreaterOrEqual(), a, b);
            public ValueOutput Eq(ValueOutput a, ValueOutput b) => Compare(new Equal { numeric = true }, a, b);
            public ValueOutput EqInt(ValueOutput a, ValueOutput b) => Compare(new Equal { numeric = false }, a, b);

            public ValueOutput And(ValueOutput a, ValueOutput b)
            {
                var unit = Add(new And());
                Value(a, unit.a);
                Value(b, unit.b);
                return unit.result;
            }

            public ValueOutput Or(ValueOutput a, ValueOutput b)
            {
                var unit = Add(new Or());
                Value(a, unit.a);
                Value(b, unit.b);
                return unit.result;
            }

            public ValueOutput Not(ValueOutput a)
            {
                var unit = Add(new Negate());
                Value(a, unit.input);
                return unit.output;
            }

            public ValueOutput Select(ValueOutput condition, ValueOutput ifTrue, ValueOutput ifFalse)
            {
                var unit = Add(new SelectUnit());
                Value(condition, unit.condition);
                Value(ifTrue, unit.ifTrue);
                Value(ifFalse, unit.ifFalse);
                return unit.selection;
            }

            public ValueOutput SelectOnInt(ValueOutput selector, Dictionary<int, ValueOutput> branches)
            {
                var unit = new SelectOnInteger();
                unit.options.AddRange(branches.Keys);
                Add(unit);
                Value(selector, unit.selector);
                foreach (var branch in unit.branches)
                    Value(branches[branch.Key], branch.Value);
                Value(branches[branches.Keys.First()], unit.@default);
                return unit.selection;
            }

            // --- flow ---

            public If If(ValueOutput condition)
            {
                var unit = Add(new If());
                Value(condition, unit.condition);
                return unit;
            }

            /// <summary>Connects the units one after another. Returns the first input of the chain.</summary>
            public ControlInput Chain(ControlOutput from, params ControlInput[] chain)
            {
                if (from != null)
                    Flow(from, chain[0]);
                for (int i = 0; i + 1 < chain.Length; i++)
                    Flow(ExitOf(chain[i]), chain[i + 1]);
                return chain[0];
            }

            static ControlOutput ExitOf(ControlInput input)
            {
                if (input.unit.controlOutputs.Count != 1)
                    throw new InvalidOperationException($"Chain: {input.unit.GetType().Name} has {input.unit.controlOutputs.Count} control outputs");
                // not controlOutputs.Single(): in VS 1.9.6 it throws whenever the collection is not empty
                return input.unit.controlOutputs[0];
            }

            /// <summary>Runs all targets in order. Sequences have at most 10 outputs, so larger lists are nested.</summary>
            public void FanOut(ControlOutput from, IList<ControlInput> targets)
            {
                const int maxOutputs = 10;
                if (targets.Count <= maxOutputs)
                {
                    var sequence = Add(new Sequence { outputCount = targets.Count });
                    Flow(from, sequence.enter);
                    for (int i = 0; i < targets.Count; i++)
                        Flow(sequence.multiOutputs[i], targets[i]);
                    return;
                }

                var groups = new List<ControlInput>();
                for (int start = 0; start < targets.Count; start += maxOutputs)
                {
                    var count = Mathf.Min(maxOutputs, targets.Count - start);
                    var group = Add(new Sequence { outputCount = count });
                    for (int i = 0; i < count; i++)
                        Flow(group.multiOutputs[i], targets[start + i]);
                    groups.Add(group.enter);
                }
                FanOut(from, groups);
            }

            // --- layout ---

            const float FlowStepX = 340f;
            const float ValueStepX = 230f;
            const float RowStepY = 110f;

            /// <summary>
            /// Flow units left to right along their control connections, one band per event/entry;
            /// the value inputs of each flow unit as a tree to its left, below the flow line.
            /// </summary>
            public void Layout()
            {
                var placed = new HashSet<IUnit>();
                float y = 0f;

                bool IsRoot(IUnit u) => u.controlOutputs.Count > 0 && u.controlInputs.All(c => !c.hasValidConnection);
                foreach (var root in graph.units.Where(IsRoot).ToList())
                {
                    var bandTop = y;
                    var bottom = y;
                    PlaceFlow(root, 0f, bandTop, placed, ref bottom);
                    y = bottom + RowStepY * 2f;
                }

                // anything left (e.g. units only reachable through values of unplaced units)
                foreach (var unit in graph.units.Where(u => !placed.Contains(u)).ToList())
                {
                    var bottom = y;
                    PlaceValueTree(unit, 0f, placed, ref bottom);
                    y = bottom + RowStepY;
                }
            }

            void PlaceFlow(IUnit unit, float x, float y, HashSet<IUnit> placed, ref float bottom)
            {
                if (placed.Contains(unit))
                    return;
                placed.Add(unit);
                unit.position = new Vector2(x, y);

                var treeY = Math.Max(bottom, y + RowStepY);
                foreach (var input in unit.valueInputs.Where(v => v.hasValidConnection))
                    PlaceValueTree(input.connection.source.unit, x - ValueStepX, placed, ref treeY);
                bottom = Math.Max(bottom, treeY);

                var branchY = y;
                foreach (var output in unit.controlOutputs.Where(c => c.hasValidConnection))
                {
                    var next = output.connection.destination.unit;
                    if (placed.Contains(next))
                        continue;
                    PlaceFlow(next, x + FlowStepX, branchY, placed, ref bottom);
                    branchY = bottom + RowStepY;
                }
            }

            void PlaceValueTree(IUnit unit, float x, HashSet<IUnit> placed, ref float y)
            {
                if (placed.Contains(unit))
                    return;
                placed.Add(unit);

                var top = y;
                foreach (var input in unit.valueInputs.Where(v => v.hasValidConnection))
                    PlaceValueTree(input.connection.source.unit, x - ValueStepX, placed, ref y);

                if (y == top)
                {
                    unit.position = new Vector2(x, y);
                    y += RowStepY;
                }
                else
                {
                    unit.position = new Vector2(x, (top + y - RowStepY) * 0.5f);
                }
            }
        }
    }

    static class CalculatorSceneBuilderUtil
    {
        public static void EnsureFolder(string path)
        {
            if (AssetDatabase.IsValidFolder(path)) return;
            var parent = System.IO.Path.GetDirectoryName(path).Replace('\\', '/');
            EnsureFolder(parent);
            AssetDatabase.CreateFolder(parent, System.IO.Path.GetFileName(path));
        }
    }
}
