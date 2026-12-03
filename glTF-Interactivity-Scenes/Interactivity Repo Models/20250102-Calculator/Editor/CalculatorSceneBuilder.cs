using System.Collections.Generic;
using Unity.VisualScripting;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;

namespace Calculator.Editor
{
    /// <summary>
    /// Builds the Calculator sample scene on top of the calculator.glb model.
    ///
    /// Keys: the model's tall "+" key is split into a square "+" key (dark, like the other
    /// operators) and a square magenta "=" key below it. Both reuse the geometry of the square
    /// "-" key with UVs remapped into Textures/CalculatorKeys.png.
    ///
    /// Display: <see cref="DigitCount"/> digit quads ("Digit 0" = rightmost) showing cells of
    /// Textures/CalculatorDisplay.png (32 cells: 0-9, E, r, o, -, blank, blank, then 0-9 with a
    /// decimal point) through the material's texture offset, so the display can show decimal
    /// numbers, a leading minus and "Error".
    ///
    /// Logic: <see cref="CalculatorGraphBuilder"/> (subgraph assets + the embedded main graph).
    ///
    /// Both textures come from Editor/Tools~/make_calculator_textures.py.
    /// The generated scene replaces hand edits: change this builder and rerun it.
    /// </summary>
    public static class CalculatorSceneBuilder
    {
        const string Folder = "Packages/com.needle.gltf-interactivity-scenes/Interactivity Repo Models/20250102-Calculator";
        const string ScenePath = Folder + "/Calculator.unity";
        const string MeshFolder = Folder + "/Meshes";
        const string MaterialFolder = Folder + "/Materials";
        const string KeysTexturePath = Folder + "/Textures/CalculatorKeys.png";
        const string DisplayTexturePath = Folder + "/Textures/CalculatorDisplay.png";
        const string DigitTemplateMaterialPath = "Packages/com.needle.gltf-interactivity-scenes/Test Scenes/Common/N01.mat";

        public const int DigitCount = 7;
        public const int DisplayCells = 32;
        public const int CellE = 10, CellR = 11, CellO = 12, CellMinus = 13, CellBlank = 14;
        /// <summary>Cells 16-25: the digits 0-9 with a decimal point.</summary>
        public const int CellDotOffset = 16;

        // Layout taken from the original two-digit display (N01 = ones, N10 = tens).
        static readonly Vector3 Digit0Position = new Vector3(-0.444f, 0.208f, -0.668f);
        const float DigitPitch = 0.142f;
        static readonly Quaternion DigitRotation = Quaternion.Euler(63.53f, 180.01f, 0f);
        static readonly Vector3 DigitScale = new Vector3(0.133f, 0.164f, 0.206f);

        // Key grid rows (local z): row "4 5 6" and row "1 2 3".
        const float RowZ456 = 0.404f;
        const float RowZ123 = 0.729f;

        const string KeysMaterialName = "CalculatorKeys";
        const string PlusKeyName = "Button additive";
        const string EqualsKeyName = "Button equals";
        const string SquareKeyTemplateName = "Button substract";
        static readonly string[] OldDisplayObjects = { "N10", "N01", "Negative" };

        [MenuItem("glTF Interactivity/Calculator/Rebuild Calculator Scene")]
        public static void Build()
        {
            if (EditorApplication.isPlayingOrWillChangePlaymode)
            {
                Debug.LogError("CalculatorSceneBuilder: exit play mode first (scene changes made in play mode are lost).");
                return;
            }

            var scene = EditorSceneManager.GetActiveScene();
            if (scene.path != ScenePath)
            {
                if (!EditorSceneManager.SaveCurrentModifiedScenesIfUserWantsTo())
                    return;
                scene = EditorSceneManager.OpenScene(ScenePath, OpenSceneMode.Single);
            }

            var calculator = GameObject.Find("calculator");
            if (calculator == null)
            {
                Debug.LogError("CalculatorSceneBuilder: no 'calculator' object in " + ScenePath);
                return;
            }

            EnsureFolder(MeshFolder);
            EnsureFolder(MaterialFolder);
            ConfigureTextures();

            BuildKeys(calculator.transform);
            var digits = BuildDisplay(calculator.transform);
            SetDisplayText(digits, "0");
            CalculatorGraphBuilder.Build(calculator, digits);

            EditorSceneManager.MarkSceneDirty(scene);
            EditorSceneManager.SaveScene(scene);
            Debug.Log("CalculatorSceneBuilder: scene rebuilt.");
        }

        #region Keys

        static void BuildKeys(Transform calculator)
        {
            var template = calculator.Find(SquareKeyTemplateName);
            var plus = calculator.Find(PlusKeyName);
            var plusSource = plus.GetComponent<MeshRenderer>().sharedMaterial;

            var material = CreateOrUpdateMaterial(MaterialFolder + "/" + KeysMaterialName + ".mat", plusSource, m =>
                m.SetTexture("baseColorTexture", AssetDatabase.LoadAssetAtPath<Texture2D>(KeysTexturePath)));

            var templateMesh = template.GetComponent<MeshFilter>().sharedMesh;
            var plusMesh = CreateKeyMesh(templateMesh, 0, "Calculator Key Plus");
            var equalsMesh = CreateKeyMesh(templateMesh, 1, "Calculator Key Equals");

            SetupKey(plus, template, plusMesh, material, RowZ456);

            var equals = calculator.Find(EqualsKeyName);
            if (equals == null)
            {
                equals = new GameObject(EqualsKeyName, typeof(MeshFilter), typeof(MeshRenderer), typeof(BoxCollider)).transform;
                equals.SetParent(calculator, false);
                equals.SetSiblingIndex(plus.GetSiblingIndex() + 1);
            }
            SetupKey(equals, template, equalsMesh, material, RowZ123);
        }

        // Key labels in the glb's 4x4 key atlas (Ziffernblatt), top row first. The tall "+" spans the
        // two bottom rows of the last column.
        static readonly string[,] AtlasLabels =
        {
            { "0", "C", "x", "/" },
            { "7", "8", "9", "-" },
            { "4", "5", "6", "+" },
            { "1", "2", "3", "+" },
        };

        /// <summary>
        /// Every key under the calculator by the label printed on it ("0"-"9", "C", "+", "-", "x", "/", "="),
        /// read from where its UVs sit in the texture, because the glb's node names don't all match
        /// their labels.
        /// </summary>
        public static Dictionary<string, Transform> KeysByLabel(Transform calculator)
        {
            var keys = new Dictionary<string, Transform>();
            foreach (Transform child in calculator)
            {
                var renderer = child.GetComponent<MeshRenderer>();
                var filter = child.GetComponent<MeshFilter>();
                if (!child.name.StartsWith("Button") || renderer == null || filter == null || filter.sharedMesh == null)
                    continue;

                var min = new Vector2(float.MaxValue, float.MaxValue);
                var max = new Vector2(float.MinValue, float.MinValue);
                foreach (var uv in filter.sharedMesh.uv)
                {
                    min = Vector2.Min(min, uv);
                    max = Vector2.Max(max, uv);
                }
                var center = (min + max) * 0.5f;

                string label;
                if (renderer.sharedMaterial != null && renderer.sharedMaterial.name == KeysMaterialName)
                    label = center.x < 0.5f ? "+" : "=";   // CalculatorKeys.png: [+ | =]
                else
                    label = AtlasLabels[Mathf.Clamp((int) ((1f - center.y) * 4f), 0, 3), Mathf.Clamp((int) (center.x * 4f), 0, 3)];

                if (keys.ContainsKey(label))
                    throw new System.InvalidOperationException($"CalculatorSceneBuilder: '{keys[label].name}' and '{child.name}' both show '{label}'");
                keys.Add(label, child);
            }
            return keys;
        }

        static void SetupKey(Transform key, Transform template, Mesh mesh, Material material, float rowZ)
        {
            var p = template.localPosition;
            key.localPosition = new Vector3(p.x, p.y, rowZ);
            key.localRotation = template.localRotation;
            key.localScale = template.localScale;
            key.GetComponent<MeshFilter>().sharedMesh = mesh;
            key.GetComponent<MeshRenderer>().sharedMaterial = material;

            var templateCollider = template.GetComponent<BoxCollider>();
            var collider = key.GetComponent<BoxCollider>();
            collider.center = templateCollider.center;
            collider.size = templateCollider.size;
        }

        /// <summary>Copy of the square key mesh with its UV square remapped to one half of CalculatorKeys.png.</summary>
        static Mesh CreateKeyMesh(Mesh source, int tile, string name)
        {
            var uvs = source.uv;
            var min = new Vector2(float.MaxValue, float.MaxValue);
            var max = new Vector2(float.MinValue, float.MinValue);
            foreach (var uv in uvs)
            {
                min = Vector2.Min(min, uv);
                max = Vector2.Max(max, uv);
            }

            var remapped = new Vector2[uvs.Length];
            for (int i = 0; i < uvs.Length; i++)
            {
                var n = new Vector2((uvs[i].x - min.x) / (max.x - min.x), (uvs[i].y - min.y) / (max.y - min.y));
                remapped[i] = new Vector2((tile + n.x) * 0.5f, n.y);
            }

            var path = MeshFolder + "/" + name + ".asset";
            var mesh = AssetDatabase.LoadAssetAtPath<Mesh>(path);
            var isNew = mesh == null;
            if (isNew) mesh = new Mesh();
            mesh.Clear();
            mesh.name = name;
            mesh.vertices = source.vertices;
            mesh.normals = source.normals;
            mesh.tangents = source.tangents;
            mesh.uv = remapped;
            mesh.subMeshCount = source.subMeshCount;
            for (int s = 0; s < source.subMeshCount; s++)
                mesh.SetTriangles(source.GetTriangles(s), s);
            mesh.RecalculateBounds();

            if (isNew) AssetDatabase.CreateAsset(mesh, path);
            else EditorUtility.SetDirty(mesh);
            return mesh;
        }

        #endregion

        #region Display

        static List<Transform> BuildDisplay(Transform calculator)
        {
            foreach (var oldName in OldDisplayObjects)
            {
                var old = calculator.Find(oldName);
                if (old != null) Object.DestroyImmediate(old.gameObject);
            }

            var template = AssetDatabase.LoadAssetAtPath<Material>(DigitTemplateMaterialPath);
            var texture = AssetDatabase.LoadAssetAtPath<Texture2D>(DisplayTexturePath);
            var quad = Resources.GetBuiltinResource<Mesh>("Quad.fbx");

            var digits = new List<Transform>();
            for (int i = 0; i < DigitCount; i++)
            {
                var name = "Digit " + i;
                var digit = calculator.Find(name);
                if (digit == null)
                {
                    digit = new GameObject(name, typeof(MeshFilter), typeof(MeshRenderer)).transform;
                    digit.SetParent(calculator, false);
                }
                digit.SetAsLastSibling();
                digit.localPosition = Digit0Position + Vector3.right * (DigitPitch * i);
                digit.localRotation = DigitRotation;
                digit.localScale = DigitScale;
                digit.GetComponent<MeshFilter>().sharedMesh = quad;

                // One material per digit: each digit's glyph is its material's texture offset.
                var material = CreateOrUpdateMaterial($"{MaterialFolder}/CalculatorDigit{i}.mat", template, m =>
                {
                    m.mainTexture = texture;
                    m.mainTextureScale = new Vector2(1f / DisplayCells, 1f);
                    m.mainTextureOffset = Vector2.zero;
                });
                digit.GetComponent<MeshRenderer>().sharedMaterial = material;
                digits.Add(digit);
            }

            // Remove digits left over from a build with a larger DigitCount.
            for (int i = DigitCount; ; i++)
            {
                var extra = calculator.Find("Digit " + i);
                if (extra == null) break;
                Object.DestroyImmediate(extra.gameObject);
            }
            return digits;
        }

        public static int CellOf(char c)
        {
            if (c >= '0' && c <= '9') return c - '0';
            switch (c)
            {
                case 'E': return CellE;
                case 'r': return CellR;
                case 'o': return CellO;
                case '-': return CellMinus;
                default: return CellBlank;
            }
        }

        /// <summary>Right-aligned text on the display (edit-time preview and the scene's start state).
        /// A '.' puts the decimal point on the digit before it.</summary>
        static void SetDisplayText(List<Transform> digits, string text)
        {
            var cells = new List<int>();
            foreach (var c in text)
            {
                if (c == '.' && cells.Count > 0 && cells[cells.Count - 1] <= 9)
                    cells[cells.Count - 1] += CellDotOffset;
                else
                    cells.Add(CellOf(c));
            }

            for (int i = 0; i < digits.Count; i++)
            {
                var cellIndex = cells.Count - 1 - i;
                var cell = cellIndex >= 0 ? cells[cellIndex] : CellBlank;
                var material = digits[i].GetComponent<MeshRenderer>().sharedMaterial;
                material.mainTextureOffset = new Vector2((float) cell / DisplayCells, 0f);
                EditorUtility.SetDirty(material);
            }
        }

        static List<Transform> FindDigits()
        {
            var calculator = GameObject.Find("calculator");
            var digits = new List<Transform>();
            if (calculator == null) return digits;
            for (int i = 0; i < DigitCount; i++)
            {
                var digit = calculator.transform.Find("Digit " + i);
                if (digit != null) digits.Add(digit);
            }
            return digits;
        }

        [MenuItem("glTF Interactivity/Calculator/Preview Display/0")]
        static void PreviewZero() => SetDisplayText(FindDigits(), "0");

        [MenuItem("glTF Interactivity/Calculator/Preview Display/-123456")]
        static void PreviewNumber() => SetDisplayText(FindDigits(), "-123456");

        [MenuItem("glTF Interactivity/Calculator/Preview Display/-3.14159")]
        static void PreviewDecimals() => SetDisplayText(FindDigits(), "-3.14159");

        [MenuItem("glTF Interactivity/Calculator/Preview Display/Error")]
        static void PreviewError() => SetDisplayText(FindDigits(), "Error");

        #endregion

        #region Assets

        static void ConfigureTextures()
        {
            ConfigureTexture(KeysTexturePath, false);
            ConfigureTexture(DisplayTexturePath, true);
        }

        static void ConfigureTexture(string path, bool hasAlpha)
        {
            var importer = (TextureImporter) AssetImporter.GetAtPath(path);
            if (importer == null)
            {
                Debug.LogError("CalculatorSceneBuilder: missing texture " + path);
                return;
            }
            importer.textureType = TextureImporterType.Default;
            importer.sRGBTexture = true;
            importer.alphaSource = hasAlpha ? TextureImporterAlphaSource.FromInput : TextureImporterAlphaSource.None;
            importer.alphaIsTransparency = hasAlpha;
            importer.wrapMode = TextureWrapMode.Clamp;
            importer.mipmapEnabled = true;
            importer.npotScale = TextureImporterNPOTScale.None;
            importer.maxTextureSize = 1024;
            importer.textureCompression = TextureImporterCompression.Uncompressed;
            importer.SaveAndReimport();
        }

        static Material CreateOrUpdateMaterial(string path, Material source, System.Action<Material> configure)
        {
            var material = AssetDatabase.LoadAssetAtPath<Material>(path);
            if (material == null)
            {
                material = new Material(source);
                configure(material);
                AssetDatabase.CreateAsset(material, path);
            }
            else
            {
                material.shader = source.shader;
                material.CopyPropertiesFromMaterial(source);
                configure(material);
                EditorUtility.SetDirty(material);
            }
            return material;
        }

        static void EnsureFolder(string path)
        {
            if (AssetDatabase.IsValidFolder(path)) return;
            var parent = System.IO.Path.GetDirectoryName(path).Replace('\\', '/');
            EnsureFolder(parent);
            AssetDatabase.CreateFolder(parent, System.IO.Path.GetFileName(path));
        }

        #endregion
    }
}
