#if HAVE_VISUAL_SCRIPTING
using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.RegularExpressions;
using Tests.Editor;
using Unity.VisualScripting;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.EventSystems;

namespace TowerDefense.Editor
{
    /// <summary>
    /// Gameplay and layout constants shared by the scene and graph builders.
    /// Layout values are duplicated in Models~/build_towerdefense.py (Unity coordinates there too).
    /// </summary>
    internal static class TD
    {
        public const string Folder = "Packages/com.needle.gltf-interactivity-scenes/Interactivity Repo Models/20261208-TowerDefense";
        public const string ScenePath = Folder + "/TowerDefense.unity";
        public const string ModelsPath = Folder + "/Models/TowerDefenseModels.glb";
        public const string DefinitionPath = Folder + "/TowerDefense.modeldef.asset";
        public const string MaterialFolder = Folder + "/Materials";
        public const string GraphFolder = Folder + "/Graphs";
        public const string SubgraphFolder = Folder + "/Subgraphs";

        // grid
        public const float Cell = 1.5f;
        public const int Cols = 12, Rows = 8;
        public static readonly Vector2Int[] PathCells =
            { new(-2, 6), new(2, 6), new(2, 1), new(6, 1), new(6, 6), new(9, 6), new(9, 2), new(13, 2) };
        public const float ParkY = -100f;          // pooled objects wait far below the map
        public const float ParkedBelow = -50f;     // "is parked" test

        public static Vector3 CellCenter(int c, int r) =>
            new Vector3(-Cols * Cell / 2f + (c + 0.5f) * Cell, 0f, -Rows * Cell / 2f + (r + 0.5f) * Cell);

        // camera + HUD (HUD units: half the visible height = 1)
        public static readonly Vector3 CameraPosition = new Vector3(0f, 18.5f, -15.8f);
        public const float CameraPitch = 52f, CameraFov = 40f;
        // Yaw of the "World" root that holds the map, camera and light (see WrapWorld). The game only uses local
        // transforms inside it, so this only changes how the scene sits in glTF viewers that use their own camera.
        public const float WorldYaw = 180f;

        // enemies: Runner, Klaus (cactus), Tank
        public static readonly string[] EnemyNames = { "Runner", "Cactus", "Tank" };
        public static readonly int[] EnemyPool = { 16, 8, 6 };
        public static readonly float[] EnemyHp = { 40f, 75f, 220f };
        public static readonly float[] EnemySpeed = { 2.8f, 1.9f, 1.05f };
        public static readonly float[] EnemyArmor = { 0f, 0f, 4f };
        public static readonly int[] EnemyBounty = { 4, 7, 17 };
        public static readonly int[] EnemyLeak = { 1, 1, 3 };
        public static int EnemyPoolStart(int kind) => EnemyPool.Take(kind).Sum();
        public static int EnemyCount => EnemyPool.Sum();
        public const float HpPerWave = 0.22f;      // hp multiplier: 1 + HpPerWave * (wave - 1)
        public const float SpawnInterval = 0.62f;

        // towers: Arrow, Cannon, Flame (level 1..3)
        public static readonly string[] TowerNames = { "ArrowTower", "CannonTower", "FlameTower" };
        public static readonly string[] CardNames = { "CardArrow", "CardCannon", "CardFlame" };
        public static readonly int[] TowerPool = { 8, 6, 6 };
        public static readonly int[] TowerCost = { 50, 100, 80 };
        public static readonly int[][] UpgradeCost = { new[] { 40, 70 }, new[] { 80, 130 }, new[] { 60, 100 } };
        public static int TowerPoolStart(int kind) => TowerPool.Take(kind).Sum();
        public static int TowerCount => TowerPool.Sum();
        // Arrow: faster per level; Cannon: more damage; Flame: more range
        public static readonly float[] ArrowRate = { 0.6f, 0.45f, 0.32f };
        public const float ArrowDamage = 12f, ArrowRange = 4.5f, ArrowFlight = 0.16f;
        public static readonly float[] CannonDamage = { 30f, 50f, 80f };
        public const float CannonRate = 1.8f, CannonRange = 4.0f, CannonFlight = 0.55f, CannonArc = 1.6f, CannonSplash = 1.5f;
        public static readonly float[] FlameRange = { 2.5f, 3.2f, 4.0f };
        public const float FlameRate = 0.3f, FlameDamage = 4f, FlameBurst = 0.32f;
        public const float MinDamageFraction = 0.25f;   // armor never blocks more than 75%

        // economy
        public const int StartGold = 140, StartLives = 15;
        public const float FirstBuildTime = 15f, BreakTime = 10f;
        public const int WaveBonusBase = 10, WaveBonusPerWave = 5, WaveScore = 100;

        // tower child order (set by the scene builder): Base, Level2, Level3, Top|FlameCore, Projectile|FlameBurst, Explosion
        /// <summary>Scale of objects hidden by scale instead of visibility (stay unselectable, see FlameBurst).</summary>
        public const float Hidden = 0.001f;
        /// <summary>The HUD layout needs this aspect ratio; narrower screens shrink the HUD.</summary>
        public const float HudAspect = 1.4f;
        public const int ChildBase = 0, ChildLevel2 = 1, ChildLevel3 = 2, ChildTop = 3, ChildProjectile = 4, ChildExplosion = 5;
        // enemy: root (Animation) / Inner / [Turn, HpBar / [HpBack, HpFillPivot], Fire]
        public const int ChildTurn = 0, ChildHpBar = 1, ChildHpFill = 1, ChildFire = 2;
        /// <summary>Seconds an enemy keeps burning (fire shown) after the last flame burst hit it.</summary>
        public const float BurnTime = 0.7f;
        public const float ArrowTopHeight = 2.0f, CannonTopHeight = 1.4f;

        // HUD tooltips (children of Hud/Tooltips in this order, built by build_tooltips in Models~/build_towerdefense.py):
        // stat plates, tower cards, upgrade (per tower kind, to level 2 / 3, then fully upgraded), sell, skip
        public static readonly string[] StatNames = { "Gold", "Lives", "Wave", "Score" };
        public static readonly string[] TipNames =
        {
            "TipGold", "TipLives", "TipWave", "TipScore", "TipArrow", "TipCannon", "TipFlame",
            "TipUpgradeArrow2", "TipUpgradeArrow3", "TipUpgradeCannon2", "TipUpgradeCannon3", "TipUpgradeFlame2", "TipUpgradeFlame3",
            "TipUpgradeMax", "TipSell", "TipSkip",
        };
        public const int TipStats = 0, TipCards = 4, TipUpgrade = 7, TipUpgradeMax = 13, TipSell = 14, TipSkip = 15;

        // portal swirls spin around their local x axis (the disc normal), degrees per second
        public const float SwirlSpeed = 70f, SwirlFrontSpeed = -110f;
        // animated Needle flags (NeedleFlag.glb) on the keep: pole base position (Unity) and yaw.
        // Keep in sync with KEEP_FLAG_SPOTS in Models~/build_towerdefense.py
        public static readonly (Vector3 position, float yaw)[] FlagSpots =
        {
            (new Vector3(10.7f, 4.7f, -4.35f), 42f),    // gate tower, front
            (new Vector3(10.7f, 4.7f, -0.15f), 42f),    // gate tower, back
            (new Vector3(12.75f, 5.5f, -1.7f), 42f),    // main keep
        };
        /// <summary>Animations in TowerDefenseModels.glb: legacy clips of the Runner/Cactus/Tank and NeedleFlag nodes.</summary>
        public static string WalkClip(string enemy) => enemy + "Walk";
        public const string FlagClip = "FlagWave";

        public static Transform FindOrNull(Transform root, string name) =>
            root.GetComponentsInChildren<Transform>(true).FirstOrDefault(c => c.name == name);

        public static Transform Find(Transform root, string name)
        {
            var t = root.GetComponentsInChildren<Transform>(true).FirstOrDefault(c => c.name == name);
            if (!t) throw new Exception($"'{name}' not found under {root.name}");
            return t;
        }
    }

    /// <summary>
    /// Generates the "Tower Defense" sample: an endless tower defense in a fantasy RTS style.
    /// Models come from Models~/build_towerdefense.py (Blender); the logic is Visual Scripting, generated by
    /// <see cref="TowerDefenseGraphBuilder"/>. Edit the builders / the Blender script and re-run the menu item.
    /// </summary>
    public static class TowerDefenseSceneBuilder
    {
        internal class Refs
        {
            public GameObject gameManager;
            public Transform root, path, tiles, towers, enemies, highlight, highlightOk, highlightBad, rangeRing;
            public Transform hud, hudFollow, hudAnchor;
            public Transform portalSwirl, portalSwirlFront;   // front: optional
            public List<Animation> flags = new List<Animation>();
            // disabled colliders: Collider.enabled = false exports as KHR_node_selectability selectable = false
            public Collider mapCollider, highlightCollider, rangeRingCollider;
            public Transform[] cards = new Transform[3], cardSelected = new Transform[3], cardDisabled = new Transform[3];
            public Transform selectionPanel, buttonUpgrade, buttonSell, upgradeMax, upgradeDisabled, nextWave, buttonSkip, gameOver, buttonRestart;
            public Transform[] pips = new Transform[3];
            public Transform[] stats = new Transform[4];   // TD.StatNames: hover targets for the stat tooltips
            public Transform tooltips;                     // children in TD.TipNames order, all hidden
            public Material[] gold, lives, wave, score, upgradeCost, sell, countdown;   // digit 0 = rightmost
            public Material[][] cardCount = new Material[3][];   // built towers per card (1 digit, "n / pool size")
        }

        [MenuItem("glTF Interactivity/Tower Defense/Rebuild Tower Defense Scene")]
        public static void Rebuild()
        {
            if (EditorApplication.isPlayingOrWillChangePlaymode)
            {
                Debug.LogError("Leave play mode before rebuilding the Tower Defense scene.");
                return;
            }
            if (!EditorSceneManager.SaveCurrentModifiedScenesIfUserWantsTo())
                return;
            var scene = EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
            BuildInto(scene);
        }

        /// <summary>Writes the scene without touching the scenes that are open (for automation: no save dialog).</summary>
        [MenuItem("glTF Interactivity/Tower Defense/Rebuild Tower Defense Scene (keep open scenes)")]
        public static void RebuildInBackground()
        {
            if (EditorApplication.isPlayingOrWillChangePlaymode)
            {
                Debug.LogError("Leave play mode before rebuilding the Tower Defense scene.");
                return;
            }
            var previous = UnityEngine.SceneManagement.SceneManager.GetActiveScene();
            var open = Enumerable.Range(0, UnityEngine.SceneManagement.SceneManager.sceneCount)
                .Select(UnityEngine.SceneManagement.SceneManager.GetSceneAt)
                .FirstOrDefault(s => s.path == TD.ScenePath);
            if (open.IsValid())
            {
                Debug.LogError("Close TowerDefense.unity first (or use Rebuild Tower Defense Scene).");
                return;
            }
            var scene = EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Additive);
            UnityEngine.SceneManagement.SceneManager.SetActiveScene(scene);
            try
            {
                BuildInto(scene);
            }
            finally
            {
                if (previous.IsValid())
                    UnityEngine.SceneManagement.SceneManager.SetActiveScene(previous);
                EditorSceneManager.CloseScene(scene, true);
            }
        }

        /// <summary>For automated tests: builds the scene into a temporary additive scene (the graph assets are
        /// updated like in a rebuild), exports it as <paramref name="fileName"/>.glb to <paramref name="directory"/>
        /// and closes it without saving. Open scenes (also TowerDefense.unity) are left alone.</summary>
        public static void ExportForTesting(string directory, string fileName = "TowerDefense")
        {
            if (EditorApplication.isPlayingOrWillChangePlaymode)
                throw new InvalidOperationException("Leave play mode first.");
            var previous = UnityEngine.SceneManagement.SceneManager.GetActiveScene();
            var scene = EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Additive);
            UnityEngine.SceneManagement.SceneManager.SetActiveScene(scene);
            try
            {
                BuildInto(scene, save: false);
                var roots = scene.GetRootGameObjects().Where(g => g.activeInHierarchy).Select(g => g.transform).ToArray();
                var context = new UnityGLTF.ExportContext(UnityGLTF.GLTFSettings.GetOrCreateSettings())
                {
                    TexturePathRetriever = UnityGLTF.GLTFExportMenu.RetrieveTexturePath
                };
                new UnityGLTF.GLTFSceneExporter(roots, context).SaveGLB(directory, fileName);
                Debug.Log($"Tower Defense test export written to {directory}/{fileName}.glb");
            }
            finally
            {
                if (previous.IsValid() && previous.isLoaded)
                    UnityEngine.SceneManagement.SceneManager.SetActiveScene(previous);
                EditorSceneManager.CloseScene(scene, true);
            }
        }

        private static void BuildInto(UnityEngine.SceneManagement.Scene scene, bool save = true)
        {
            ConfigureModelImport(TD.ModelsPath);
            var models = AssetDatabase.LoadAssetAtPath<GameObject>(TD.ModelsPath);
            if (!models)
                throw new Exception($"Missing {TD.ModelsPath}; run Models~/build_towerdefense.py in Blender first.");
            EnsureFolder(TD.MaterialFolder);
            EnsureFolder(TD.GraphFolder);
            EnsureFolder(TD.SubgraphFolder);

            var camera = BuildEnvironment();
            var refs = BuildObjects(models, camera);
            WrapWorld(scene, refs, camera);
            BuildSceneVariables(refs);
            TowerDefenseGraphBuilder.Build(refs);
            AssetDatabase.SaveAssets();
            if (!save)
                return;
            EditorSceneManager.SaveScene(scene, TD.ScenePath);
            UpdateDefinition();
            AssetDatabase.SaveAssets();
            Debug.Log($"Tower Defense scene written to {TD.ScenePath}");
        }

        /// <summary>All models come from one glb: legacy looping clips (Animation components, as the graphs play them) and
        /// the importer's deduplication, so identical meshes and textures become one asset (and one in the export).</summary>
        private static void ConfigureModelImport(string path)
        {
            var importer = AssetImporter.GetAtPath(path);
            if (!importer) throw new Exception($"Missing {path}; run Models~/build_towerdefense.py in Blender first.");
            var so = new SerializedObject(importer);
            var anim = so.FindProperty("_importAnimations");
            var loop = so.FindProperty("_animationLoopTime");
            var dedup = so.FindProperty("_deduplicateResources");
            const int meshesAndTextures = (int)(UnityGLTF.DeduplicateOptions.Meshes | UnityGLTF.DeduplicateOptions.Textures);
            if (anim.intValue == 1 && loop.boolValue && dedup.intValue == meshesAndTextures) return;
            anim.intValue = 1;   // Legacy
            loop.boolValue = true;
            dedup.intValue = meshesAndTextures;
            so.ApplyModifiedPropertiesWithoutUndo();
            importer.SaveAndReimport();
        }

        private static AnimationClip LoadClip(string name)
        {
            var clip = AssetDatabase.LoadAllAssetsAtPath(TD.ModelsPath).OfType<AnimationClip>().FirstOrDefault(c => c.name == name);
            if (!clip) throw new Exception($"{TD.ModelsPath} has no animation '{name}'; rerun Models~/build_towerdefense.py");
            if (!clip.legacy) throw new Exception($"'{name}' is not a legacy clip (import with Animation = Legacy).");
            return clip;
        }

        /// <summary>name / copy of template (same name: the clip's paths start with it), with an Animation component
        /// on the new root that holds clip (not playing; the graphs start it).</summary>
        private static GameObject AnimatedInstance(Transform template, string name, AnimationClip clip, Transform parent)
        {
            var root = new GameObject(name);
            root.transform.SetParent(parent, false);
            var model = UnityEngine.Object.Instantiate(template.gameObject, root.transform, false);
            model.name = template.name;
            var animation = root.AddComponent<Animation>();
            animation.AddClip(clip, clip.name);
            animation.clip = clip;
            animation.playAutomatically = false;
            animation.wrapMode = WrapMode.Loop;
            return root;
        }

        #region Scene

        /// <summary>
        /// Puts the map, camera and light under a "World" root turned by TD.WorldYaw, so the in-game view stays the same.
        /// HudFollow stays a scene root: the graph copies the camera's world pose into its local pose every tick.
        /// </summary>
        private static void WrapWorld(UnityEngine.SceneManagement.Scene scene, Refs r, Camera camera)
        {
            var world = new GameObject("World").transform;
            var light = scene.GetRootGameObjects().First(g => g.name == "Directional Light").transform;
            foreach (var t in new[] { camera.transform, light, r.root })
                t.SetParent(world, false);
            world.rotation = Quaternion.Euler(0f, TD.WorldYaw, 0f);
            r.hudFollow.SetPositionAndRotation(camera.transform.position, camera.transform.rotation);
        }

        private static Camera BuildEnvironment()
        {
            var cameraGo = new GameObject("Main Camera") { tag = "MainCamera" };
            var camera = cameraGo.AddComponent<Camera>();
            camera.clearFlags = CameraClearFlags.SolidColor;
            camera.backgroundColor = new Color(0.36f, 0.52f, 0.68f);
            camera.fieldOfView = TD.CameraFov;
            camera.nearClipPlane = 0.1f;
            camera.farClipPlane = 200f;
            cameraGo.AddComponent<AudioListener>();
            cameraGo.AddComponent<PhysicsRaycaster>();
            cameraGo.transform.SetPositionAndRotation(TD.CameraPosition, Quaternion.Euler(TD.CameraPitch, 0f, 0f));

            var lightGo = new GameObject("Directional Light");
            var light = lightGo.AddComponent<Light>();
            light.type = LightType.Directional;
            light.color = new Color(1f, 0.94f, 0.84f);
            light.intensity = 1.2f;
            light.shadows = LightShadows.Soft;
            light.shadowStrength = 0.7f;
            lightGo.transform.rotation = Quaternion.Euler(50f, -35f, 0f);

            var eventSystem = new GameObject("Event System");
            eventSystem.AddComponent<EventSystem>();
            eventSystem.AddComponent<StandaloneInputModule>();

            RenderSettings.skybox = null;
            RenderSettings.ambientMode = UnityEngine.Rendering.AmbientMode.Trilight;
            RenderSettings.ambientSkyColor = new Color(0.7f, 0.78f, 0.9f);
            RenderSettings.ambientEquatorColor = new Color(0.6f, 0.62f, 0.55f);
            RenderSettings.ambientGroundColor = new Color(0.3f, 0.26f, 0.22f);
            return camera;
        }

        private static Refs BuildObjects(GameObject models, Camera camera)
        {
            var source = (GameObject)PrefabUtility.InstantiatePrefab(models);
            PrefabUtility.UnpackPrefabInstance(source, PrefabUnpackMode.Completely, InteractionMode.AutomatedAction);
            // Blender makes names unique with .001 suffixes (Base.001 ...): strip them. The animated models (enemies,
            // flag) have unique names, so their clips' paths still match.
            foreach (var t in source.GetComponentsInChildren<Transform>(true))
                t.name = Regex.Replace(t.name, @"\.\d{3}$", "");

            var r = new Refs();
            var root = new GameObject("TowerDefense").transform;
            r.root = root;
            var map = TD.Find(source.transform, "Map");
            map.SetParent(root, false);
            r.mapCollider = DisabledCollider(map);
            r.portalSwirl = TD.Find(map, "PortalSwirl");
            r.portalSwirlFront = TD.FindOrNull(map, "PortalSwirlFront");
            BuildFlags(r, source.transform);

            // GameManager: holds the game state graph (embedded, see TowerDefenseGraphBuilder)
            r.gameManager = new GameObject("GameManager");
            r.gameManager.transform.SetParent(root, false);

            // road waypoints
            r.path = new GameObject("Path").transform;
            r.path.SetParent(root, false);
            for (int i = 0; i < TD.PathCells.Length; i++)
            {
                var wp = new GameObject("Waypoint" + i).transform;
                wp.SetParent(r.path, false);
                wp.localPosition = TD.CellCenter(TD.PathCells[i].x, TD.PathCells[i].y);
            }

            BuildTiles(r, source.transform);
            BuildTowers(r, source.transform);
            BuildEnemies(r, source.transform);

            // hover highlight + range ring
            r.highlight = TD.Find(source.transform, "TileHighlight");
            r.highlight.SetParent(root, false);
            r.highlightOk = TD.Find(r.highlight, "HighlightOk");
            r.highlightBad = TD.Find(r.highlight, "HighlightBad");
            r.highlight.gameObject.SetActive(false);
            r.highlightCollider = DisabledCollider(r.highlight);
            r.rangeRing = TD.Find(source.transform, "RangeRing");
            r.rangeRing.SetParent(root, false);
            r.rangeRing.localPosition = Vector3.up * 0.12f;
            r.rangeRing.gameObject.SetActive(false);
            r.rangeRingCollider = DisabledCollider(r.rangeRing);

            BuildHud(r, source.transform, camera);

            UnityEngine.Object.DestroyImmediate(source);
            return r;
        }

        /// <summary>Needle flags on the keep: copies of the NeedleFlag model (legacy Animation, played by the GameManager).</summary>
        private static void BuildFlags(Refs r, Transform source)
        {
            if (TD.FlagSpots.Length == 0)
                return;
            var template = TD.Find(source, "NeedleFlag");
            var clip = LoadClip(TD.FlagClip);
            var group = new GameObject("KeepFlags").transform;
            group.SetParent(r.root, false);
            for (int i = 0; i < TD.FlagSpots.Length; i++)
            {
                var go = AnimatedInstance(template, "NeedleFlag_" + i, clip, group);
                go.transform.localPosition = TD.FlagSpots[i].position;
                go.transform.localRotation = Quaternion.Euler(0f, TD.FlagSpots[i].yaw, 0f);
                r.flags.Add(go.GetComponent<Animation>());
            }
        }

        private static void BuildTiles(Refs r, Transform source)
        {
            var template = TD.Find(source, "Tile");
            var pathCells = PathCellSet();
            r.tiles = new GameObject("Tiles").transform;
            r.tiles.SetParent(r.root, false);
            // one child per buildable cell (road cells have none); the graphs identify tiles by their position
            for (int row = 0; row < TD.Rows; row++)
            for (int col = 0; col < TD.Cols; col++)
            {
                if (pathCells.Contains(new Vector2Int(col, row)))
                    continue;
                var t = UnityEngine.Object.Instantiate(template.gameObject).transform;
                t.name = $"Tile_{row}_{col}";
                var box = t.gameObject.AddComponent<BoxCollider>();
                box.center = new Vector3(0f, 0.05f, 0f);
                box.size = new Vector3(TD.Cell * 0.98f, 0.1f, TD.Cell * 0.98f);
                t.SetParent(r.tiles, false);
                t.localPosition = TD.CellCenter(col, row);
            }
        }

        public static HashSet<Vector2Int> PathCellSet()
        {
            var cells = new HashSet<Vector2Int>();
            for (int i = 0; i + 1 < TD.PathCells.Length; i++)
            {
                var a = TD.PathCells[i];
                var b = TD.PathCells[i + 1];
                var n = Mathf.Max(Mathf.Abs(b.x - a.x), Mathf.Abs(b.y - a.y));
                for (int k = 0; k <= n; k++)
                {
                    var c = new Vector2Int(a.x + (b.x - a.x) * k / n, a.y + (b.y - a.y) * k / n);
                    if (c.x >= 0 && c.x < TD.Cols && c.y >= 0 && c.y < TD.Rows)
                        cells.Add(c);
                }
            }
            return cells;
        }

        private static void BuildTowers(Refs r, Transform source)
        {
            r.towers = new GameObject("Towers").transform;
            r.towers.SetParent(r.root, false);
            var arrow = TD.Find(source, "ArrowProj");
            var ball = TD.Find(source, "Cannonball");
            var explosion = TD.Find(source, "Explosion");
            for (int kind = 0; kind < 3; kind++)
            {
                var template = TD.Find(source, TD.TowerNames[kind]);
                for (int i = 0; i < TD.TowerPool[kind]; i++)
                {
                    var t = UnityEngine.Object.Instantiate(template.gameObject).transform;
                    t.name = $"{TD.TowerNames[kind]}_{i}";
                    t.SetParent(r.towers, false);
                    t.localPosition = new Vector3(0f, TD.ParkY, 0f);
                    var order = new List<Transform> { TD.Find(t, "Base"), TD.Find(t, "Level2"), TD.Find(t, "Level3") };
                    if (kind == 2)
                    {
                        order.Add(TD.Find(t, "FlameCore"));
                        order.Add(TD.Find(t, "FlameBurst"));
                    }
                    else
                    {
                        order.Add(TD.Find(t, "Top"));
                        var projectile = UnityEngine.Object.Instantiate((kind == 0 ? arrow : ball).gameObject, t).transform;
                        projectile.name = kind == 0 ? "Arrow" : "Cannonball";
                        order.Add(projectile);
                        if (kind == 1)
                        {
                            var ex = UnityEngine.Object.Instantiate(explosion.gameObject, t).transform;
                            ex.name = "Explosion";
                            order.Add(ex);
                        }
                    }
                    // all parts under one Body (child 0, in TD.Child* order): parked towers hide just the Body.
                    // Inside it Base + Top (FlameCore) and the flame burst stay on; level markers and shots follow the game.
                    var body = new GameObject("Body").transform;
                    body.SetParent(t, false);
                    var rest = t.Cast<Transform>().Where(c => c != body && !order.Contains(c)).ToList();
                    foreach (var part in order.Concat(rest))
                        part.SetParent(body, true);
                    body.SetSiblingIndex(0);
                    body.gameObject.SetActive(false);
                    for (int k = 0; k < order.Count; k++)
                        order[k].gameObject.SetActive(k == TD.ChildBase || k == TD.ChildTop || (kind == 2 && k == TD.ChildProjectile));
                    if (kind == 2)
                    {
                        // the flame burst is shown by scale while built (see TowerDefenseGraphBuilder), never selectable
                        order[TD.ChildProjectile].localScale = Vector3.one * TD.Hidden;
                        DisabledCollider(order[TD.ChildProjectile]);
                    }
                    if (kind == 1)
                        DisabledCollider(order[TD.ChildExplosion]);
                    var box = t.gameObject.AddComponent<BoxCollider>();
                    box.center = new Vector3(0f, 1.2f, 0f);
                    box.size = new Vector3(1.2f, 2.4f, 1.2f);
                }
            }
        }

        private static void BuildEnemies(Refs r, Transform source)
        {
            r.enemies = new GameObject("Enemies").transform;
            r.enemies.SetParent(r.root, false);
            for (int kind = 0; kind < 3; kind++)
            {
                var name = TD.EnemyNames[kind];
                var template = TD.Find(source, name);
                var clip = LoadClip(TD.WalkClip(name));
                for (int i = 0; i < TD.EnemyPool[kind]; i++)
                {
                    var go = AnimatedInstance(template, $"{name}_{i}", clip, r.enemies);
                    var t = go.transform;
                    t.localPosition = new Vector3(0f, TD.ParkY, 0f);
                    // root (Animation) / <name> / [<name>Turn, <name>HpBar / [HpBack, HpFillPivot], <name>Fire]
                    var inner = t.GetChild(0);
                    inner.gameObject.SetActive(false);   // parked enemies are invisible, Spawn shows them
                    TD.Find(inner, name + "Turn").SetSiblingIndex(TD.ChildTurn);
                    var hpBar = TD.Find(inner, name + "HpBar");
                    hpBar.SetSiblingIndex(TD.ChildHpBar);
                    TD.Find(hpBar, name + "HpBack").SetSiblingIndex(0);
                    TD.Find(hpBar, name + "HpFillPivot").SetSiblingIndex(TD.ChildHpFill);
                    hpBar.rotation = Quaternion.Euler(TD.CameraPitch, 0f, 0f);   // face the camera
                    // burning flames: shown by the enemy graph (Renderer.enabled = visibility only) while it burns,
                    // made unselectable once at Restart (the collider is only the target for that)
                    var fire = TD.Find(inner, name + "Fire");
                    fire.SetSiblingIndex(TD.ChildFire);
                    var fireRenderer = fire.GetComponent<MeshRenderer>();
                    fireRenderer.shadowCastingMode = UnityEngine.Rendering.ShadowCastingMode.Off;
                    fireRenderer.receiveShadows = false;
                    DisabledCollider(fire);
                }
            }
        }

        private static void BuildHud(Refs r, Transform source, Camera camera)
        {
            // HudFollow copies the active camera's pose every tick (GameManager graph). glTF viewers render with their
            // own camera, so a HUD parented to the glTF camera node would stay behind in the world.
            // To put the HUD at a fixed place instead: drop the follow step in the graph and place HudFollow.
            r.hudFollow = new GameObject("HudFollow").transform;
            r.hudFollow.SetPositionAndRotation(camera.transform.position, camera.transform.rotation);
            var anchor = new GameObject("HudAnchor").transform;
            r.hudAnchor = anchor;
            anchor.SetParent(r.hudFollow, false);
            // the HUD is built facing Blender -Y (= Unity +Z); turn it to face the camera, 1 HUD unit = half the view height.
            // Distance and scale are set by the graph from the active camera (2x near plane, field of view, aspect).
            var distance = camera.nearClipPlane * 2f;
            anchor.localPosition = new Vector3(0f, 0f, distance);
            anchor.localRotation = Quaternion.Euler(0f, 180f, 0f);
            anchor.localScale = Vector3.one * (Mathf.Tan(TD.CameraFov * 0.5f * Mathf.Deg2Rad) * distance);
            r.hud = TD.Find(source, "Hud");
            r.hud.SetParent(anchor, false);

            ConvertHudMaterials(r.hud);
            r.gold = Digits(r.hud, "Gold", 5);
            r.lives = Digits(r.hud, "Lives", 3);
            r.wave = Digits(r.hud, "Wave", 3);
            r.score = Digits(r.hud, "Score", 6);
            r.upgradeCost = Digits(r.hud, "UpgradeCost", 3);
            r.sell = Digits(r.hud, "Sell", 3);
            r.countdown = Digits(r.hud, "Countdown", 2);

            for (int k = 0; k < 3; k++)
            {
                r.cards[k] = TD.Find(r.hud, TD.CardNames[k]);
                r.cardSelected[k] = TD.Find(r.hud, TD.CardNames[k] + "Selected");
                r.cardDisabled[k] = TD.Find(r.hud, TD.CardNames[k] + "Disabled");
                r.cardCount[k] = Digits(r.hud, TD.CardNames[k] + "Count", 1);
                r.cardSelected[k].gameObject.SetActive(false);
                r.cardDisabled[k].gameObject.SetActive(false);
                r.pips[k] = TD.Find(r.hud, $"Pip{k + 1}On");
                AddColliders(r.cards[k]);
            }
            r.selectionPanel = TD.Find(r.hud, "SelectionPanel");
            r.buttonUpgrade = TD.Find(r.hud, "ButtonUpgrade");
            r.buttonSell = TD.Find(r.hud, "ButtonSell");
            r.upgradeMax = TD.Find(r.hud, "UpgradeMax");
            r.upgradeDisabled = TD.Find(r.hud, "UpgradeDisabled");
            r.nextWave = TD.Find(r.hud, "NextWave");
            r.buttonSkip = TD.Find(r.nextWave, "ButtonSkip");
            r.gameOver = TD.Find(r.hud, "GameOver");
            r.buttonRestart = TD.Find(r.hud, "ButtonRestart");
            foreach (var t in new[] { r.buttonUpgrade, r.buttonSell, r.buttonSkip, r.buttonRestart })
                AddColliders(t);
            r.selectionPanel.gameObject.SetActive(false);
            r.gameOver.gameObject.SetActive(false);
            r.upgradeMax.gameObject.SetActive(false);
            r.upgradeDisabled.gameObject.SetActive(false);

            // tooltips: hovering a stat plate, a card or a button shows one (GameManager ShowTip / HideTip).
            // Hidden at start (exported unselectable + unhoverable); the disabled collider is the target that keeps a
            // shown tooltip from catching hover, which would hide it again.
            for (int k = 0; k < TD.StatNames.Length; k++)
            {
                r.stats[k] = TD.Find(r.hud, TD.StatNames[k]);
                AddColliders(r.stats[k]);   // Unity needs colliders for pointer enter / exit
            }
            r.tooltips = TD.Find(r.hud, "Tooltips");
            for (int k = 0; k < TD.TipNames.Length; k++)
            {
                var tip = r.tooltips.Cast<Transform>().FirstOrDefault(c => c.name == TD.TipNames[k])
                          ?? throw new Exception($"Tooltip '{TD.TipNames[k]}' missing; rerun Models~/build_towerdefense.py");
                tip.SetSiblingIndex(k);
                tip.gameObject.SetActive(false);
                DisabledCollider(tip);
            }
            if (r.tooltips.childCount != TD.TipNames.Length)
                throw new Exception("Hud/Tooltips has tooltips that TD.TipNames does not know");
        }

        private static Collider DisabledCollider(Transform t)
        {
            var collider = t.gameObject.AddComponent<BoxCollider>();
            collider.enabled = false;
            return collider;
        }

        private static void AddColliders(Transform t)
        {
            foreach (var mf in t.GetComponentsInChildren<MeshFilter>(true))
                if (!mf.GetComponent<Collider>())
                    mf.gameObject.AddComponent<BoxCollider>();
        }

        /// <summary>HUD materials become unlit (exported with KHR_materials_unlit) so the HUD reads the same in every
        /// viewer. Digit quads get one Unlit/Texture material each: the digit is the material's texture offset.</summary>
        private static void ConvertHudMaterials(Transform hud)
        {
            var converted = new Dictionary<Material, Material>();
            foreach (var renderer in hud.GetComponentsInChildren<MeshRenderer>(true))
            {
                var materials = renderer.sharedMaterials;
                for (int i = 0; i < materials.Length; i++)
                {
                    var m = materials[i];
                    if (!m) continue;
                    if (m.name.StartsWith("Digit_"))
                    {
                        materials[i] = SaveMaterial(m.name, "Unlit/Texture", n =>
                        {
                            n.mainTexture = m.GetTexture("baseColorTexture");
                            n.mainTextureScale = Vector2.one;   // the quad's UVs already cover one atlas cell
                            n.mainTextureOffset = Vector2.zero;
                        });
                        continue;
                    }
                    if (m.name.StartsWith("HudFont_"))
                    {
                        // the font atlas (glyph quads): unlit, alpha blended, tinted with the colour in the name
                        if (!converted.TryGetValue(m, out var font))
                        {
                            if (!ColorUtility.TryParseHtmlString("#" + m.name.Substring("HudFont_".Length), out var tint))
                                throw new Exception($"Font material '{m.name}' has no colour in its name");
                            converted[m] = font = SaveFontMaterial(m.name, m.GetTexture("baseColorTexture"), tint);
                        }
                        materials[i] = font;
                        continue;
                    }
                    if (m.name == "HudDisabled") continue;   // transparent overlay: keep the imported blend material
                    if (!converted.TryGetValue(m, out var unlit))
                    {
                        var tex = m.HasProperty("baseColorTexture") ? m.GetTexture("baseColorTexture") : null;
                        var color = m.HasProperty("baseColorFactor") ? m.GetColor("baseColorFactor") : Color.white;
                        unlit = tex
                            ? SaveMaterial("Hud_" + m.name, "Unlit/Texture", n => n.mainTexture = tex)
                            : SaveMaterial("Hud_" + m.name, "Unlit/Color", n => n.color = color);
                        converted[m] = unlit;
                    }
                    materials[i] = unlit;
                }
                renderer.sharedMaterials = materials;
                renderer.shadowCastingMode = UnityEngine.Rendering.ShadowCastingMode.Off;
                renderer.receiveShadows = false;
            }
            // drop Hud_* materials of earlier builds that nothing uses any more (e.g. the old per-colour materials,
            // now cells of the HudPalette texture)
            var used = new HashSet<string>();
            foreach (var m in converted.Values) used.Add(AssetDatabase.GetAssetPath(m));
            foreach (var guid in AssetDatabase.FindAssets("Hud_ t:Material", new[] { TD.MaterialFolder }))
            {
                var path = AssetDatabase.GUIDToAssetPath(guid);
                if (System.IO.Path.GetFileName(path).StartsWith("Hud_") && !used.Contains(path))
                    AssetDatabase.DeleteAsset(path);
            }
        }

        /// <summary>UnityGLTF's unlit transparent shader: exports as KHR_materials_unlit, alphaMode BLEND, tint as factor.</summary>
        private static Material SaveFontMaterial(string name, Texture atlas, Color tint)
        {
            var map = new UnityGLTF.UnlitGraphMap { BaseColorTexture = atlas, BaseColorFactor = tint, AlphaMode = GLTF.Schema.AlphaMode.BLEND };
            var path = $"{TD.MaterialFolder}/{name}.mat";
            var material = AssetDatabase.LoadAssetAtPath<Material>(path);
            if (!material)
            {
                material = map.Material;
                material.name = name;
                AssetDatabase.CreateAsset(material, path);
            }
            else
            {
                material.shader = map.Material.shader;
                material.CopyPropertiesFromMaterial(map.Material);
                EditorUtility.SetDirty(material);
            }
            return material;
        }

        private static Material[] Digits(Transform hud, string name, int count)
        {
            var result = new Material[count];
            for (int i = 0; i < count; i++)
                result[i] = TD.Find(hud, $"{name}Digit{i}").GetComponent<MeshRenderer>().sharedMaterial;
            return result;
        }

        private static Material SaveMaterial(string name, string shader, Action<Material> configure)
        {
            var path = $"{TD.MaterialFolder}/{name}.mat";
            var material = AssetDatabase.LoadAssetAtPath<Material>(path);
            if (!material)
            {
                material = new Material(Shader.Find(shader)) { name = name };
                configure(material);
                AssetDatabase.CreateAsset(material, path);
            }
            else
            {
                material.shader = Shader.Find(shader);
                configure(material);
                EditorUtility.SetDirty(material);
            }
            return material;
        }

        /// <summary>Shared graphs (enemies, towers, tiles) reach the global objects through scene variables.</summary>
        private static void BuildSceneVariables(Refs r)
        {
            var go = new GameObject("VisualScripting SceneVariables");
            if (!go.GetComponent<Variables>()) go.AddComponent<Variables>();
            go.AddComponent<SceneVariables>();
            var declarations = go.GetComponent<Variables>().declarations;
            void Declare(string name, object value, Type type)
            {
                declarations.Set(name, value);
                declarations.GetDeclaration(name).typeHandle = new SerializableType(type.AssemblyQualifiedName);
            }
            Declare("GameManager", r.gameManager, typeof(GameObject));
            Declare("Enemies", r.enemies.gameObject, typeof(GameObject));
            Declare("Tiles", r.tiles.gameObject, typeof(GameObject));
            Declare("Path", r.path.gameObject, typeof(GameObject));
        }

        private static void UpdateDefinition()
        {
            var definition = AssetDatabase.LoadAssetAtPath<SampleModelDefinition>(TD.DefinitionPath);
            if (!definition)
            {
                definition = ScriptableObject.CreateInstance<SampleModelDefinition>();
                AssetDatabase.CreateAsset(definition, TD.DefinitionPath);
            }
            definition.scene = AssetDatabase.LoadAssetAtPath<SceneAsset>(TD.ScenePath);
            definition.modelFolderName = "TowerDefense";
            definition.fileName = "TowerDefense";
            definition.label = "Tower Defense";
            definition.description =
                "Endless tower defense on a grid. Pick a tower card (Arrow 50, Cannon 100, Flame 80 gold), then click a free " +
                "stone tile to build it. Click a tower to upgrade it (3 levels: arrows shoot faster, cannons hit harder, " +
                "flames reach further) or sell it for half of what it cost. Goblin runners, Klaus the cactus and armored " +
                "brutes walk from the portal to the keep; every one that gets through costs lives. Short breaks between " +
                "waves (SKIP starts the next wave at once, the seconds left are paid out as gold), points for kills and " +
                "cleared waves. Enemies caught in the flame tower's fire keep burning for a moment.";
            EditorUtility.SetDirty(definition);
        }

        internal static void EnsureFolder(string path)
        {
            if (AssetDatabase.IsValidFolder(path)) return;
            var parent = System.IO.Path.GetDirectoryName(path)!.Replace('\\', '/');
            EnsureFolder(parent);
            AssetDatabase.CreateFolder(parent, System.IO.Path.GetFileName(path));
        }

        #endregion
    }
}
#endif
