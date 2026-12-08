#if HAVE_VISUAL_SCRIPTING
using System;
using System.Linq;
using Tests.Editor;
using Unity.VisualScripting;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.EventSystems;
using GraphBuilder = Tests.Editor.PerformanceTestSceneBuilder.GraphBuilder;

namespace BowShooting.Editor
{
    /// <summary>
    /// Generates the "Bow Shooting" sample from Models/BowShootingModels.glb (built by Models~/build_bowshooting.py)
    /// and a Visual Scripting graph on the "BowShooting" root. One push button drives it; its label and cap show what
    /// a click does now (LOCK AIM / SHOOT! / WAIT...), the new label pops in:
    ///  - state 0 (aim): the bow swings up and down, LOCK AIM locks the angle
    ///  - state 1 (power): the power gauge pumps and the string is drawn, SHOOT! releases the arrow
    ///  - state 2 (flight): the arrow leaves at 8..24 m/s depending on the power and flies with gravity and quadratic
    ///    air drag, nose along its velocity, spinning around its shaft and flexing sideways right after release.
    ///    Crossing the target face within the boss radius (at the interpolated crossing point) sticks the arrow and
    ///    shows HIT! (or BULLSEYE! in the gold); landing sticks it into the ground, landing or leaving the island
    ///    shows MISS. The faster the arrow, the deeper it sticks.
    ///  - state 3 (result): the stuck arrow quivers, after a short pause the bow reloads by itself
    ///  In states 2 and 3 the button shows WAIT... and ignores clicks.
    /// On start the graph plays FlagWave (blend shape animation of the Needle flag, imported as a legacy clip).
    /// Edit this file / the Blender script and re-run the menu item; the scene is generated.
    /// </summary>
    public static class BowShootingSceneBuilder
    {
        private const string Folder = "Packages/com.needle.gltf-interactivity-scenes/Interactivity Repo Models/20250617-BowShooting";
        private const string ScenePath = Folder + "/BowShooting.unity";
        private const string ModelsPath = Folder + "/Models/BowShootingModels.glb";
        private const string DefinitionPath = Folder + "/BowShooting.modeldef.asset";

        // Layout, keep in sync with build_bowshooting.py (Blender +X = Unity -X)
        private const float TargetDistance = 22.8f;
        private const float BossRadius = 1.15f;     // straw boss: everything inside counts as a hit
        private const float GoldRadius = 0.2f;      // gold rings of the painted face: bullseye
        private const float MaxDraw = 0.65f;        // nock travel at full power

        // Gameplay
        private const float WaveSpeed = 0.55f;      // swings per second of the aim/power oscillation
        private const float MinAim = 8f, AimRange = 67f;
        private const float MinPower = 0.12f;
        private const float MinSpeed = 8f, MaxSpeed = 24f;  // launch speed at power 0 / 1 (m/s)
        private const float Gravity = 9.81f;
        private const float Drag = 0.008f;          // quadratic air drag: dv/dt = -Drag * |v| * v
        private const float SpinRate = 900f;        // roll around the shaft in flight (deg/s, from the fletching)
        private const float WobbleAngle = 7f, WobbleFrequency = 9f, WobbleDecay = 0.2f;   // sideways flex after release
        private const float EmbedPerSpeed = 0.015f, MinEmbed = 0.1f, MaxEmbed = 0.32f;    // faster arrows stick deeper
        private const float QuiverTarget = 5f, QuiverGround = 3f;                         // shake after sticking (deg)
        private const float QuiverFrequency = 7f, QuiverDecay = 0.35f;
        private const float LostX = -26f;           // past the island edge (island spans Unity x 3.3 .. -25.8)
        private const float PopupDuration = 0.45f;
        private const float ResultHold = 2.5f;      // seconds the result stays before the bow reloads
        private const float PressDepth = 0.1f;      // button cap travel
        private const float LabelPopScale = 0.6f;   // a new button label pops in from this scale
        private const float LabelPopDuration = 0.3f;

        // button faces: ButtonLabel<Face> + ButtonCap<Face>
        private static readonly string[] Faces = { "Aim", "Shoot", "Wait" };
        private const int FaceAim = 0, FaceShoot = 1, FaceWait = 2;

        private static readonly Vector2 EaseOutBackA = new Vector2(0.34f, 1.56f), EaseOutBackB = new Vector2(0.64f, 1f);

        private class Refs
        {
            public GameObject root;
            public Transform bowPivot, stringTop, stringBottom, nockedArrow, shootStart, aimGuide, powerFill;
            public Transform arrow, boss, faceCenter, popupHit, popupBullseye, popupMiss;
            public Button button;
            public Animation flagAnimation;
            public Vector3 nockRest;
            public float stringTopLength, stringBottomLength;
        }

        private class Button
        {
            public Transform root, cap;
            public Transform[] labels, caps;  // per face
            public Vector3 capRest;
        }

        [MenuItem("glTF Interactivity/Bow Shooting/Rebuild Bow Shooting Scene")]
        public static void Rebuild()
        {
            if (EditorApplication.isPlayingOrWillChangePlaymode)
            {
                Debug.LogError("Leave play mode before rebuilding the Bow Shooting scene.");
                return;
            }
            if (!EditorSceneManager.SaveCurrentModifiedScenesIfUserWantsTo())
                return;

            var models = AssetDatabase.LoadAssetAtPath<GameObject>(ModelsPath);
            if (!models)
                throw new Exception($"Missing {ModelsPath}; run Models~/build_bowshooting.py in Blender first.");

            var scene = EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
            BuildEnvironment();
            var refs = BuildObjects(models);
            BuildGraph(refs);
            EditorSceneManager.SaveScene(scene, ScenePath);
            UpdateDefinition();
            AssetDatabase.SaveAssets();
            Debug.Log($"Bow Shooting scene written to {ScenePath}");
        }

        #region Scene

        private static void BuildEnvironment()
        {
            var cameraGo = new GameObject("Main Camera") { tag = "MainCamera" };
            var camera = cameraGo.AddComponent<Camera>();
            camera.clearFlags = CameraClearFlags.SolidColor;
            camera.backgroundColor = new Color(0.72f, 0.83f, 0.92f);
            camera.fieldOfView = 30f;
            camera.nearClipPlane = 0.3f;
            camera.farClipPlane = 400f;
            cameraGo.AddComponent<AudioListener>();
            cameraGo.AddComponent<PhysicsRaycaster>();
            cameraGo.transform.SetPositionAndRotation(new Vector3(-11.4f, 9.14f, 28.41f), Quaternion.Euler(14f, 180f, 0f));

            var lightGo = new GameObject("Directional Light");
            var light = lightGo.AddComponent<Light>();
            light.type = LightType.Directional;
            light.color = new Color(1f, 0.93f, 0.8f);
            light.intensity = 1.25f;
            light.shadows = LightShadows.Soft;
            light.shadowStrength = 0.75f;
            lightGo.transform.rotation = Quaternion.Euler(42f, 150f, 0f);

            var eventSystem = new GameObject("Event System");
            eventSystem.AddComponent<EventSystem>();
            eventSystem.AddComponent<StandaloneInputModule>();

            RenderSettings.skybox = null;
            RenderSettings.ambientMode = UnityEngine.Rendering.AmbientMode.Trilight;
            RenderSettings.ambientSkyColor = new Color(0.72f, 0.8f, 0.92f);
            RenderSettings.ambientEquatorColor = new Color(0.62f, 0.64f, 0.56f);
            RenderSettings.ambientGroundColor = new Color(0.32f, 0.27f, 0.22f);
        }

        private static Refs BuildObjects(GameObject models)
        {
            var root = (GameObject)PrefabUtility.InstantiatePrefab(models);
            PrefabUtility.UnpackPrefabInstance(root, PrefabUnpackMode.Completely, InteractionMode.AutomatedAction);
            root.name = "BowShooting";

            var r = new Refs
            {
                root = root,
                bowPivot = Find(root, "BowPivot"),
                stringTop = Find(root, "StringTop"),
                stringBottom = Find(root, "StringBottom"),
                nockedArrow = Find(root, "NockedArrow"),
                shootStart = Find(root, "ShootStart"),
                aimGuide = Find(root, "AimGuide"),
                powerFill = Find(root, "PowerFillPivot"),
                arrow = Find(root, "Arrow"),
                boss = Find(root, "Boss"),
                faceCenter = Find(root, "FaceCenter"),
                popupHit = Find(root, "PopupHit"),
                popupBullseye = Find(root, "PopupBullseye"),
                popupMiss = Find(root, "PopupMiss"),
                button = FindButton(root),
            };

            Find(root, "Target").localPosition = new Vector3(-TargetDistance, 0f, 0f);
            // the arrow model points along +Z: ShootStart (= release direction) points along the bow's -X
            r.shootStart.localRotation = Quaternion.Euler(0f, 270f, 0f);
            r.nockRest = r.nockedArrow.localPosition;
            r.stringTopLength = r.stringTop.localPosition.y - r.nockRest.y;
            r.stringBottomLength = r.nockRest.y - r.stringBottom.localPosition.y;
            r.powerFill.localScale = new Vector3(1f, 0f, 1f);

            r.arrow.position = r.shootStart.position;
            r.arrow.rotation = r.shootStart.rotation;
            r.arrow.gameObject.SetActive(false);

            var popupPosition = new Vector3(-TargetDistance, 5.3f, 0.8f);
            foreach (var popup in new[] { r.popupHit, r.popupBullseye, r.popupMiss })
            {
                popup.localPosition = popupPosition;
                popup.gameObject.SetActive(false);
            }

            // initially the button shows LOCK AIM
            for (int i = 0; i < Faces.Length; i++)
            {
                r.button.labels[i].gameObject.SetActive(i == FaceAim);
                r.button.caps[i].gameObject.SetActive(i == FaceAim);
            }

            // the importer (legacy animations) puts the clips on the root; FlagWave loops the flag's blend shapes
            r.flagAnimation = root.GetComponent<Animation>();
            var flagWave = r.flagAnimation ? r.flagAnimation.GetClip("FlagWave") : null;
            if (!flagWave)
                throw new Exception($"No FlagWave clip on the root: import {ModelsPath} with Animation = Legacy.");
            r.flagAnimation.clip = flagWave;
            r.flagAnimation.playAutomatically = true;

            // Colliders for clicks in the editor (glTF viewers raycast the meshes)
            foreach (var meshFilter in Find(root, "Environment").GetComponentsInChildren<MeshFilter>(true))
                meshFilter.gameObject.AddComponent<MeshCollider>();
            foreach (var name in new[] { "Stand", "Bow", "Easel", "BossMesh", "ButtonBase" })
                Find(root, name).gameObject.AddComponent<MeshCollider>();
            foreach (var t in r.button.labels.Concat(r.button.caps))
                t.gameObject.AddComponent<MeshCollider>();
            return r;
        }

        private static Button FindButton(GameObject root)
        {
            var button = new Button
            {
                root = Find(root, "Button"),
                cap = Find(root, "ButtonCap"),
                labels = Faces.Select(face => Find(root, "ButtonLabel" + face)).ToArray(),
                caps = Faces.Select(face => Find(root, "ButtonCap" + face)).ToArray(),
            };
            button.capRest = button.cap.localPosition;
            return button;
        }

        private static Transform Find(GameObject root, string name)
        {
            var t = root.GetComponentsInChildren<Transform>(true).FirstOrDefault(c => c.name == name);
            if (!t) throw new Exception($"'{name}' not found in {ModelsPath}");
            return t;
        }

        private static void UpdateDefinition()
        {
            var definition = AssetDatabase.LoadAssetAtPath<SampleModelDefinition>(DefinitionPath);
            if (!definition) return;
            definition.description =
                "Archery range with one push button whose label shows what it does: \"LOCK AIM\" stops the swinging bow at " +
                "the current angle, \"SHOOT!\" releases the arrow at the current power, \"WAIT...\" while the arrow flies. " +
                "Hit the target for HIT!, the gold center for BULLSEYE!; the bow reloads by itself. A Needle flag waves in the wind.";
            EditorUtility.SetDirty(definition);
        }

        #endregion

        #region Graph

        private static void BuildGraph(Refs r)
        {
            var g = new GraphBuilder();
            g.Declare("state", 0);
            g.Declare("wave", 0f);
            g.Declare("power", 0f);
            g.Declare("velocity", Vector3.zero);
            g.Declare("prevX", 0f);
            g.Declare("prevY", 0f);
            g.Declare("flightTime", 0f);
            g.Declare("pitch", 0f);
            g.Declare("roll", 0f);
            g.Declare("hitY", 0f);
            g.Declare("quiver", 0f);
            g.Declare("resultTime", 0f);

            var face = r.faceCenter.position;
            var planeOffset = Mathf.Abs(r.shootStart.position.z - face.z);
            var hitRadius = Mathf.Sqrt(BossRadius * BossRadius - planeOffset * planeOffset);
            var goldRadius = Mathf.Sqrt(Mathf.Max(0.01f, GoldRadius * GoldRadius - planeOffset * planeOffset));

            // ---------------- Start: wave the flag ----------------
            g.Row(-300f);
            var start = g.Add(new Start());
            var playFlag = g.Add(new InvokeMember(new Member(typeof(Animation), nameof(Animation.Play), Type.EmptyTypes)));
            playFlag.target.SetDefaultValue(r.flagAnimation);
            GraphBuilder.Flow(start.trigger, playFlag.enter);

            // ---------------- Update ----------------
            g.Row(0f);
            var update = g.Add(new Update());
            var time = g.Add(new GetMember(new Member(typeof(Time), nameof(Time.time))), 0f, 160f).value;
            var phase = g.Sub(g.Mod(g.Mul(time, WaveSpeed), 1f), 0.5f);
            var setWave = g.Set("wave", g.Mul(Abs(g, phase), 2f));
            GraphBuilder.Flow(update.trigger, setWave.assign);
            var updateSwitch = g.Switch(g.Get("state"), 0, 1, 2, 3);
            GraphBuilder.Flow(setWave.assigned, updateSwitch.enter);

            // state 0: aim
            g.Row(400f);
            var aimAngle = g.Mul(g.Sum(g.Mul(g.Get("wave"), AimRange), MinAim), -1f);
            var aim = g.SetTransform(r.bowPivot, nameof(Transform.localRotation), g.Euler(g.Literal(0f), g.Literal(0f), aimAngle));
            GraphBuilder.Flow(g.Branch(updateSwitch, 0), aim.assign);

            // state 1: power, draw the string
            g.Row(800f);
            var setPower = g.Set("power", g.Sum(g.Mul(g.Get("wave"), 1f - MinPower), MinPower));
            GraphBuilder.Flow(g.Branch(updateSwitch, 1), setPower.assign);
            var draw = g.Mul(g.Get("power"), MaxDraw);
            var chain = Chain(setPower.assigned,
                g.SetTransform(r.powerFill, nameof(Transform.localScale), g.Vec3(g.Literal(1f), g.Get("power"), g.Literal(1f))),
                g.SetTransform(r.nockedArrow, nameof(Transform.localPosition),
                    g.Vec3(g.Sum(draw, r.nockRest.x), g.Literal(r.nockRest.y), g.Literal(r.nockRest.z))));
            chain = StringDraw(g, chain, r.stringTop, draw, r.stringTopLength, 1f);
            StringDraw(g, chain, r.stringBottom, draw, r.stringBottomLength, -1f);

            // state 2: flight
            g.Row(1300f);
            BuildFlight(g, g.Branch(updateSwitch, 2), r, face.x, hitRadius);

            // state 3: the stuck arrow quivers around its tip, then reload
            g.Row(1900f);
            var dt = g.Add(new GetMember(new Member(typeof(Time), nameof(Time.deltaTime))), 0f, 160f).value;
            var setResultTime = g.Set("resultTime", g.Sum(g.Get("resultTime"), dt));
            GraphBuilder.Flow(g.Branch(updateSwitch, 3), setResultTime.assign);
            var quiver = Oscillation(g, g.Get("resultTime"), g.Get("quiver"), QuiverFrequency, QuiverDecay);
            chain = Chain(setResultTime.assigned,
                g.SetTransform(r.arrow, nameof(Transform.localRotation),
                    g.Euler(g.Sum(g.Get("pitch"), quiver), g.Sum(g.Mul(quiver, 0.6f), -90f), g.Get("roll"))));
            var reloadIf = If(g, chain, g.Greater(g.Get("resultTime"), g.Literal(ResultHold)));
            chain = Chain(reloadIf.ifTrue,
                SetActive(g, r.popupHit, false),
                SetActive(g, r.popupBullseye, false),
                SetActive(g, r.popupMiss, false),
                SetTransform(g, r.nockedArrow, nameof(Transform.localPosition), r.nockRest),
                SetActive(g, r.nockedArrow, true),
                SetActive(g, r.aimGuide, true),
                SetTransform(g, r.powerFill, nameof(Transform.localScale), new Vector3(1f, 0f, 1f)),
                g.Set("state", g.Literal(0)));
            Face(g, chain, r.button, FaceAim);

            // ---------------- Button ----------------
            // one push button: state 0 = LOCK AIM, state 1 = SHOOT!, other states (WAIT...) ignore the click
            g.Row(2200f);
            var click = g.OnClick(r.button.root.gameObject);
            var buttonSwitch = g.Switch(g.Get("state"), 0, 1);
            GraphBuilder.Flow(click.trigger, buttonSwitch.enter);

            // LOCK AIM
            var aimLogic = PressButton(g, g.Branch(buttonSwitch, 0), r.button);
            chain = Chain(aimLogic, g.Set("state", g.Literal(1)));
            Face(g, chain, r.button, FaceShoot);

            // SHOOT!
            g.Row(2500f);
            var shootLogic = PressButton(g, g.Branch(buttonSwitch, 1), r.button);
            var shootStartRotation = g.GetTransform(r.shootStart, nameof(Transform.rotation));
            var launchSpeed = g.Sum(g.Mul(g.Get("power"), MaxSpeed - MinSpeed), MinSpeed);
            var setVelocity = g.Set("velocity", g.GenericMul(shootStartRotation,
                g.Vec3(g.Literal(0f), g.Literal(0f), launchSpeed)));
            GraphBuilder.Flow(shootLogic, setVelocity.assign);
            chain = Chain(setVelocity.assigned,
                g.SetTransform(r.arrow, nameof(Transform.localPosition), g.GetTransform(r.shootStart, nameof(Transform.position))),
                g.SetTransform(r.arrow, nameof(Transform.localRotation), g.GetTransform(r.shootStart, nameof(Transform.rotation))),
                SetActive(g, r.arrow, true),
                SetActive(g, r.nockedArrow, false),
                SetActive(g, r.aimGuide, false),
                SetTransform(g, r.stringTop, nameof(Transform.localRotation), Quaternion.identity),
                SetTransform(g, r.stringTop, nameof(Transform.localScale), Vector3.one),
                SetTransform(g, r.stringBottom, nameof(Transform.localRotation), Quaternion.identity),
                SetTransform(g, r.stringBottom, nameof(Transform.localScale), Vector3.one),
                g.Set("resultTime", g.Literal(0f)),
                g.Set("flightTime", g.Literal(0f)),
                g.Set("quiver", g.Literal(0f)),
                g.Set("state", g.Literal(2)));
            Face(g, chain, r.button, FaceWait);

            // ---------------- Results ----------------
            g.Row(3200f);
            BuildHit(g, r, face, goldRadius);
            g.Row(3800f);
            var landed = g.Receive("arrowLanded", 0);
            var missX = g.Clamp(g.Property(typeof(Vector3), "x", g.GetTransform(r.arrow, nameof(Transform.localPosition))), -24f, -3f);
            chain = Chain(landed.trigger,
                g.Set("state", g.Literal(3)),
                g.SetTransform(r.popupMiss, nameof(Transform.localPosition), g.Vec3(missX, g.Literal(2.4f), g.Literal(0.8f))));
            ShowPopup(g, chain, r.popupMiss);

            g.Row(4100f);
            var lost = g.Receive("arrowLost", 0);
            chain = Chain(lost.trigger,
                SetActive(g, r.arrow, false),
                g.Set("state", g.Literal(3)),
                SetTransform(g, r.popupMiss, nameof(Transform.localPosition), new Vector3(-24f, 4.5f, 0.8f)));
            ShowPopup(g, chain, r.popupMiss);

            PerformanceTestSceneBuilder.CheckControlPaths(g.graph);
            var machine = r.root.AddComponent<ScriptMachine>();
            machine.nest.SwitchToEmbed(g.graph);
        }

        private static void BuildFlight(GraphBuilder g, ControlOutput enter, Refs r, float faceX, float hitRadius)
        {
            var dt = g.Add(new GetMember(new Member(typeof(Time), nameof(Time.deltaTime))), 0f, 160f).value;
            // semi-implicit Euler: v += (gravity - Drag * |v| * v) * dt, then p += v * dt
            var oldVelocity = g.Get("velocity");
            var oldSpeed = g.Property(typeof(Vector3), nameof(Vector3.magnitude), oldVelocity);
            var gravityStep = g.GenericMul(g.Literal(new Vector3(0f, -Gravity, 0f)), dt);
            var draggedVelocity = g.GenericMul(oldVelocity, g.Sub(1f, g.Mul(g.Mul(oldSpeed, dt), Drag)));
            var setVelocity = g.Set("velocity", g.Vec3Add(gravityStep, draggedVelocity));
            GraphBuilder.Flow(enter, setVelocity.assign);

            var position = g.GetTransform(r.arrow, nameof(Transform.localPosition));
            var velocity = g.Get("velocity");
            var heading = g.Mul(g.Mathf2(nameof(Mathf.Atan2), g.Property(typeof(Vector3), "y", velocity),
                g.Property(typeof(Vector3), "x", velocity)), Mathf.Rad2Deg);
            var flightTime = g.Get("flightTime");
            var wobble = Oscillation(g, flightTime, g.Literal(WobbleAngle), WobbleFrequency, WobbleDecay);
            var chain = Chain(setVelocity.assigned,
                g.Set("flightTime", g.Sum(g.Get("flightTime"), dt)),
                g.Set("prevX", g.Property(typeof(Vector3), "x", position)),
                g.Set("prevY", g.Property(typeof(Vector3), "y", position)),
                g.SetTransform(r.arrow, nameof(Transform.localPosition), g.Vec3Add(position, g.GenericMul(velocity, dt))),
                // the arrow model points along +Z: roll around the shaft, pitch by the heading, then turn +Z to -X
                // (plus the sideways flex)
                g.Set("pitch", g.Sum(heading, 180f)),
                g.Set("roll", g.Mul(g.Get("flightTime"), SpinRate)),
                g.SetTransform(r.arrow, nameof(Transform.localRotation),
                    g.Euler(g.Get("pitch"), g.Sum(wobble, -90f), g.Get("roll"))));

            var newPosition = g.GetTransform(r.arrow, nameof(Transform.localPosition));
            var x = g.Property(typeof(Vector3), "x", newPosition);
            var y = g.Property(typeof(Vector3), "y", newPosition);
            var prevX = g.Get("prevX");
            var prevY = g.Get("prevY");
            var crossed = g.And(LessOrEqual(g, x, faceX), g.Greater(prevX, g.Literal(faceX)));
            var crossIf = If(g, chain, crossed);

            // where the step crossed the face plane: a fast arrow moves ~0.4 m per frame
            var faceT = g.Div(g.Sub(prevX, faceX), g.Sub(prevX, x));
            var setHitY = g.Set("hitY", g.Sum(prevY, g.Mul(g.Sub(y, prevY), faceT)));
            GraphBuilder.Flow(crossIf.ifTrue, setHitY.assign);
            var faceY = r.faceCenter.position.y;
            var insideIf = If(g, setHitY.assigned, g.Less(Abs(g, g.Sub(g.Get("hitY"), faceY)), hitRadius));
            GraphBuilder.Flow(insideIf.ifTrue, g.Trigger("arrowHit").enter);

            // landed: stick the tip into the ground where the step crossed y = 0, along the flight direction
            var groundIf = If(g, crossIf.ifFalse, LessOrEqual(g, y, 0f));
            var groundT = g.Div(prevY, g.Sub(prevY, y));
            var groundPoint = g.Vec3(g.Sum(prevX, g.Mul(g.Sub(x, prevX), groundT)), g.Literal(0f),
                g.Property(typeof(Vector3), "z", newPosition));
            var landChain = Chain(groundIf.ifTrue,
                g.SetTransform(r.arrow, nameof(Transform.localPosition), g.Vec3Add(groundPoint, StickOffset(g))),
                g.Set("quiver", g.Literal(QuiverGround)));
            GraphBuilder.Flow(landChain, g.Trigger("arrowLanded").enter);

            var lostIf = If(g, groundIf.ifFalse, g.Less(x, LostX));
            GraphBuilder.Flow(lostIf.ifTrue, g.Trigger("arrowLost").enter);
        }

        /// <summary>How far the tip goes in past the impact point: along the flight direction, deeper when faster.</summary>
        private static ValueOutput StickOffset(GraphBuilder g)
        {
            var velocity = g.Get("velocity");
            var speed = g.Property(typeof(Vector3), nameof(Vector3.magnitude), velocity);
            var depth = g.Clamp(g.Mul(speed, EmbedPerSpeed), MinEmbed, MaxEmbed);
            return g.GenericMul(g.Normalize3(velocity), depth);
        }

        /// <summary>amplitude * e^(-t / decay) * sin(2 pi frequency t)</summary>
        private static ValueOutput Oscillation(GraphBuilder g, ValueOutput time, ValueOutput amplitude, float frequency, float decay)
        {
            var envelope = g.Mul(amplitude, g.Mathf1(nameof(Mathf.Exp), g.Mul(time, -1f / decay)));
            return g.Mul(envelope, g.Mathf1(nameof(Mathf.Sin), g.Mul(time, 2f * Mathf.PI * frequency)));
        }

        private static void BuildHit(GraphBuilder g, Refs r, Vector3 face, float goldRadius)
        {
            var hit = g.Receive("arrowHit", 0);
            var sequence = g.Sequence(3);
            GraphBuilder.Flow(hit.trigger, sequence.enter);

            // stick the arrow into the boss where it crossed the face
            var position = g.GetTransform(r.arrow, nameof(Transform.localPosition));
            var impact = g.Vec3(g.Literal(face.x), g.Get("hitY"), g.Property(typeof(Vector3), "z", position));
            Chain(sequence.multiOutputs[0],
                g.SetTransform(r.arrow, nameof(Transform.localPosition), g.Vec3Add(impact, StickOffset(g))),
                g.Set("quiver", g.Literal(QuiverTarget)),
                g.Set("state", g.Literal(3)));

            // HIT! or BULLSEYE!
            var dy = Abs(g, g.Sub(g.Get("hitY"), face.y));
            var bullseyeIf = If(g, sequence.multiOutputs[1], g.Less(dy, goldRadius));
            ShowPopup(g, bullseyeIf.ifTrue, r.popupBullseye);
            ShowPopup(g, bullseyeIf.ifFalse, r.popupHit);

            // the boss wobbles
            var wobble = new[] { (-6f, 0.07f), (4f, 0.12f), (-2f, 0.12f), (0f, 0.16f) };
            var previous = sequence.multiOutputs[2];
            foreach (var (angle, duration) in wobble)
            {
                var step = Interpolate(g, r.boss, nameof(Transform.localRotation), Quaternion.Euler(0f, angle, 0f), duration, false);
                GraphBuilder.Flow(previous, step.assign);
                previous = step.done;
            }
        }

        /// <summary>The cap dips in and springs back; returns the flow for the button's action.</summary>
        private static ControlOutput PressButton(GraphBuilder g, ControlOutput enter, Button button)
        {
            var sequence = g.Sequence(2);
            GraphBuilder.Flow(enter, sequence.enter);
            // the cap sticks out towards the camera (+Z), pressing pushes it into the board
            var down = Interpolate(g, button.cap, nameof(Transform.localPosition), button.capRest + Vector3.back * PressDepth, 0.07f, false);
            var up = Interpolate(g, button.cap, nameof(Transform.localPosition), button.capRest, 0.16f, true);
            GraphBuilder.Flow(sequence.multiOutputs[0], down.assign);
            GraphBuilder.Flow(down.done, up.assign);
            return sequence.multiOutputs[1];
        }

        /// <summary>Shows the label and cap of one face (LOCK AIM / SHOOT! / WAIT...), hides the others and pops the
        /// new label in.</summary>
        private static void Face(GraphBuilder g, ControlOutput enter, Button button, int face)
        {
            var units = new System.Collections.Generic.List<IUnit>();
            for (int i = 0; i < Faces.Length; i++)
            {
                units.Add(SetActive(g, button.labels[i], i == face));
                units.Add(SetActive(g, button.caps[i], i == face));
            }
            units.Add(SetTransform(g, button.labels[face], nameof(Transform.localScale), Vector3.one * LabelPopScale));
            units.Add(Interpolate(g, button.labels[face], nameof(Transform.localScale), Vector3.one, LabelPopDuration, true));
            Chain(enter, units.ToArray());
        }

        private static void ShowPopup(GraphBuilder g, ControlOutput enter, Transform popup)
        {
            var pop = Interpolate(g, popup, nameof(Transform.localScale), Vector3.one, PopupDuration, true);
            Chain(enter,
                SetActive(g, popup, true),
                SetTransform(g, popup, nameof(Transform.localScale), Vector3.one * 0.05f),
                pop);
        }

        private static ControlOutput StringDraw(GraphBuilder g, ControlOutput enter, Transform half, ValueOutput draw, float length, float sign)
        {
            var angle = g.Mul(g.Mathf2(nameof(Mathf.Atan2), draw, g.Literal(length)), Mathf.Rad2Deg * sign);
            var stretch = g.Div(g.Mathf1(nameof(Mathf.Sqrt), g.Sum(g.Mul(draw, draw), length * length)), length);
            return Chain(enter,
                g.SetTransform(half, nameof(Transform.localRotation), g.Euler(g.Literal(0f), g.Literal(0f), angle)),
                g.SetTransform(half, nameof(Transform.localScale), g.Vec3(g.Literal(1f), stretch, g.Literal(1f))));
        }

        // ---- small unit helpers ----

        /// <summary>Connects the units in series (assign/enter -> assigned/exit) and returns the last output.</summary>
        private static ControlOutput Chain(ControlOutput from, params IUnit[] units)
        {
            foreach (var unit in units)
            {
                GraphBuilder.Flow(from, unit.controlInputs.First());
                from = unit.controlOutputs.First();
            }
            return from;
        }

        private static InvokeMember SetActive(GraphBuilder g, Transform target, bool active)
        {
            var unit = g.Add(new InvokeMember(new Member(typeof(GameObject), nameof(GameObject.SetActive), new[] { typeof(bool) })));
            unit.target.SetDefaultValue(target.gameObject);
            unit.inputParameters[0].SetDefaultValue(active);
            return unit;
        }

        private static SetMember SetTransform(GraphBuilder g, Transform target, string member, object value)
        {
            var unit = g.Add(new SetMember(new Member(typeof(Transform), member)));
            unit.target.SetDefaultValue(target);
            Assign(g, unit.input, value);
            return unit;
        }

        /// <summary>Quaternion inputs have no inline default value in VS: those go through a Quaternion.Euler node.</summary>
        private static void Assign(GraphBuilder g, ValueInput input, object value)
        {
            if (value is Quaternion q)
            {
                var e = q.eulerAngles;
                GraphBuilder.Value(g.Euler(g.Literal(e.x), g.Literal(e.y), g.Literal(e.z)), input);
            }
            else
                input.SetDefaultValue(value);
        }

        private static void Connect<T>(GraphBuilder g, ValueInput input, T value) => GraphBuilder.Value(g.Literal(value), input);

        private static InterpolateMember Interpolate(GraphBuilder g, Transform target, string member, object value, float duration, bool overshoot)
        {
            var unit = g.Add(new InterpolateMember(new Member(typeof(Transform), member)));
            unit.target.SetDefaultValue(target);
            // all inputs connected (InterpolateMember re-applies its own defaults when the graph is deserialized)
            if (value is Vector3 v)
                Connect(g, unit.input, v);
            else
                Assign(g, unit.input, value);
            Connect(g, unit.duration, duration);
            Connect(g, unit.pointA, overshoot ? EaseOutBackA : new Vector2(0.42f, 0f));
            Connect(g, unit.pointB, overshoot ? EaseOutBackB : new Vector2(0.58f, 1f));
            return unit;
        }

        private static If If(GraphBuilder g, ControlOutput enter, ValueOutput condition)
        {
            var unit = g.Add(new If());
            GraphBuilder.Value(condition, unit.condition);
            GraphBuilder.Flow(enter, unit.enter);
            return unit;
        }

        private static ValueOutput Abs(GraphBuilder g, ValueOutput value)
        {
            var unit = g.Add(new ScalarAbsolute(), 0f, 60f);
            GraphBuilder.Value(value, unit.input);
            return unit.output;
        }

        private static ValueOutput LessOrEqual(GraphBuilder g, ValueOutput a, float b)
        {
            var unit = g.Add(new LessOrEqual(), 0f, 60f);
            GraphBuilder.Value(a, unit.a);
            GraphBuilder.Value(g.Literal(b), unit.b);
            return unit.comparison;
        }

        #endregion
    }
}
#endif
