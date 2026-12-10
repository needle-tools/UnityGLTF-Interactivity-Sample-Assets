#if HAVE_VISUAL_SCRIPTING
using System;
using System.Collections.Generic;
using System.Linq;
using Tests.Editor;
using Unity.VisualScripting;
using UnityEditor;
using UnityEngine;
using UnityEngine.EventSystems;
using GraphBuilder = Tests.Editor.PerformanceTestSceneBuilder.GraphBuilder;
using Refs = TowerDefense.Editor.TowerDefenseSceneBuilder.Refs;

namespace TowerDefense.Editor
{
    /// <summary>
    /// Generates the Tower Defense logic as Visual Scripting graphs:
    ///  - GameManager (embedded graph on "GameManager"): waves, spawning, gold/lives/score, build menu, upgrade/sell, HUD
    ///  - Graphs/TD_Enemy (shared by all Runner/Cactus/Tank instances): walk the path, take hits, die, leak
    ///  - Graphs/TD_ArrowTower, TD_CannonTower, TD_FlameTower (shared per tower type): find a target, shoot, upgrade, sell
    ///  - Graphs/TD_Tile (shared by all build tiles): hover; Graphs/TD_TileGrid (on Tiles): clicks of all tiles
    ///  - Subgraphs/TD_FindTarget, TD_HitInRadius, TD_ShowDigit, TD_PopIn
    /// Objects talk through targeted custom events. References between objects are child indices (ints) of the
    /// Enemies / Towers / Tiles groups, which the shared graphs reach through scene variables.
    /// </summary>
    internal static class TowerDefenseGraphBuilder
    {
        private class Subgraphs
        {
            public ScriptGraphAsset findTarget, hitInRadius, showDigit, popIn;
        }

        public static void Build(Refs r)
        {
            var s = new Subgraphs
            {
                findTarget = SaveGraph(TD.SubgraphFolder, "TD_FindTarget", BuildFindTarget()),
                hitInRadius = SaveGraph(TD.SubgraphFolder, "TD_HitInRadius", BuildHitInRadius()),
                showDigit = SaveGraph(TD.SubgraphFolder, "TD_ShowDigit", BuildShowDigit()),
                popIn = SaveGraph(TD.SubgraphFolder, "TD_PopIn", BuildPopIn()),
            };

            var enemy = SaveGraph(TD.GraphFolder, "TD_Enemy", BuildEnemy());
            foreach (Transform t in r.enemies)
                t.gameObject.AddComponent<ScriptMachine>().nest.SwitchToMacro(enemy);

            for (int kind = 0; kind < 3; kind++)
            {
                var tower = SaveGraph(TD.GraphFolder, "TD_" + TD.TowerNames[kind], BuildTower(kind, s));
                for (int i = 0; i < TD.TowerPool[kind]; i++)
                    r.towers.GetChild(TD.TowerPoolStart(kind) + i).gameObject.AddComponent<ScriptMachine>().nest.SwitchToMacro(tower);
            }

            var tile = SaveGraph(TD.GraphFolder, "TD_Tile", BuildTile());
            foreach (Transform t in r.tiles)
                t.gameObject.AddComponent<ScriptMachine>().nest.SwitchToMacro(tile);
            var grid = SaveGraph(TD.GraphFolder, "TD_TileGrid", BuildTileGrid());
            r.tiles.gameObject.AddComponent<ScriptMachine>().nest.SwitchToMacro(grid);

            var gm = BuildGameManager(r, s);
            PerformanceTestSceneBuilder.CheckControlPaths(gm);
            r.gameManager.AddComponent<ScriptMachine>().nest.SwitchToEmbed(gm);
        }

        private static ScriptGraphAsset SaveGraph(string folder, string name, FlowGraph graph)
        {
            var path = $"{folder}/{name}.asset";
            var asset = AssetDatabase.LoadAssetAtPath<ScriptGraphAsset>(path);
            if (!asset)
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

        #region Subgraphs

        /// <summary>origin, range -> found, index: the nearest enemy (child of Enemies) within range.
        /// Parked enemies wait far below the map, so they are never in range.</summary>
        private static FlowGraph BuildFindTarget()
        {
            var g = new TG();
            g.Declare("bestDistance", 0f);
            g.Declare("best", 0);
            g.Declare("found", false);
            var input = g.SubInput(("origin", typeof(Vector3)), ("range", typeof(float)));
            var range = input.valueOutputs["range"];
            var loop = g.Loop(TD.EnemyCount);
            g.Chain(input.controlOutputs["enter"],
                g.SetMany(new[] { ("found", g.B(false)), ("best", g.I(0)), ("bestDistance", g.Mul(range, range)) }),
                loop);
            g.Row(300f);
            var enemy = g.Child(g.SceneVar("Enemies"), loop.currentIndex);
            var d2 = g.SqrDistance(g.LocalPos(enemy), input.valueOutputs["origin"]);
            var closer = g.If(loop.body, g.Less(d2, g.Get("bestDistance")));
            g.Chain(closer.ifTrue, g.SetMany(new[] { ("bestDistance", d2), ("best", loop.currentIndex), ("found", g.B(true)) }));
            g.Row(600f);
            var output = g.SubOutput(("found", typeof(bool)), ("index", typeof(int)));
            GraphBuilder.Value(g.Get("found"), output.valueInputs["found"]);
            GraphBuilder.Value(g.Get("best"), output.valueInputs["index"]);
            GraphBuilder.Flow(loop.exit, output.controlInputs["exit"]);
            return g.graph;
        }

        /// <summary>center, radius, damage, armorFactor, burnUntil: sends Hit to every enemy within radius.</summary>
        private static FlowGraph BuildHitInRadius()
        {
            var g = new TG();
            var input = g.SubInput(("center", typeof(Vector3)), ("radius", typeof(float)), ("damage", typeof(float)), ("armorFactor", typeof(float)),
                ("burnUntil", typeof(float)));
            var loop = g.Loop(TD.EnemyCount);
            GraphBuilder.Flow(input.controlOutputs["enter"], loop.enter);
            g.Row(300f);
            var enemy = g.Child(g.SceneVar("Enemies"), loop.currentIndex);
            var radius = input.valueOutputs["radius"];
            var inside = g.If(loop.body, g.Less(g.SqrDistance(g.LocalPos(enemy), input.valueOutputs["center"]), g.Mul(radius, radius)));
            g.Chain(inside.ifTrue, g.Send(enemy, "Hit", input.valueOutputs["damage"], input.valueOutputs["armorFactor"], input.valueOutputs["burnUntil"]));
            g.Row(600f);
            var output = g.SubOutput();
            GraphBuilder.Flow(loop.exit, output.controlInputs["exit"]);
            return g.graph;
        }

        /// <summary>material, value, place (1, 10, 100 ...): shows one decimal digit of value through the digit atlas
        /// (16 cells, cell 10 is blank). Leading zeros are blank, except in the ones place.</summary>
        private static FlowGraph BuildShowDigit()
        {
            var g = new TG();
            var input = g.SubInput(("material", typeof(Material)), ("value", typeof(int)), ("place", typeof(int)));
            var value = input.valueOutputs["value"];
            var place = input.valueOutputs["place"];
            var digit = g.IntMod(g.IntDiv(value, place), 10);
            var blank = g.And(g.Greater(place, g.I(1)), g.Less(value, place));
            var cell = g.Select(blank, g.I(10), digit);
            var set = g.Add(new InvokeMember(new Member(typeof(Material), nameof(Material.SetTextureOffset), new[] { typeof(string), typeof(Vector2) })));
            GraphBuilder.Value(input.valueOutputs["material"], set.target);
            set.inputParameters[0].SetDefaultValue("_MainTex");
            GraphBuilder.Value(g.Vec2(g.Div(cell, 16f), g.F(0f)), set.inputParameters[1]);
            var output = g.SubOutput();
            g.Chain(input.controlOutputs["enter"], set);
            GraphBuilder.Flow(set.exit, output.controlInputs["exit"]);
            return g.graph;
        }

        /// <summary>Pops the machine's own object in: scale 0.6 -> 1 with overshoot.</summary>
        private static FlowGraph BuildPopIn()
        {
            var g = new TG();
            var input = g.SubInput();
            var output = g.SubOutput();
            var exit = g.Chain(input.controlOutputs["enter"],
                g.SetM(typeof(Transform), nameof(Transform.localScale), null, g.Literal(Vector3.one * 0.6f)),
                g.InterpolateSelf(nameof(Transform.localScale), Vector3.one, 0.3f, true));
            GraphBuilder.Flow(exit, output.controlInputs["exit"]);
            return g.graph;
        }

        #endregion

        #region Enemy

        private static FlowGraph BuildEnemy()
        {
            var g = new TG();
            g.Declare("alive", false);
            g.Declare("dying", false);
            g.Declare("hp", 0f);
            g.Declare("maxHp", 1f);
            g.Declare("speed", 0f);
            g.Declare("armor", 0f);
            g.Declare("bounty", 0);
            g.Declare("leak", 0);
            g.Declare("waypoint", 0);
            g.Declare("dyingTime", 0f);
            g.Declare("burnUntil", 0f);   // Time.time until which the enemy burns (flame tower hits)
            const float DeathTime = 0.3f;

            ValueOutput Inner() => g.Child(null, g.I(0));
            ValueOutput Turn() => g.Child(Inner(), g.I(TD.ChildTurn));
            ValueOutput HpBar() => g.Child(Inner(), g.I(TD.ChildHpBar));
            ValueOutput HpFill() => g.Child(HpBar(), g.I(TD.ChildHpFill));
            ValueOutput Fire() => g.Child(Inner(), g.I(TD.ChildFire));
            ValueOutput Path() => g.SceneVar("Path");
            ValueOutput GameManager() => g.SceneVar("GameManager");

            // Spawn(hp, speed, armor, bounty, leak): appear at the portal and start walking
            g.Row(0f);
            var spawn = g.Receive("Spawn", 5);
            g.Chain(spawn.trigger,
                g.SetMany(new[]
                {
                    ("hp", g.Arg(spawn, 0)), ("maxHp", g.Arg(spawn, 0)), ("speed", g.Arg(spawn, 1)), ("armor", g.Arg(spawn, 2)),
                    ("bounty", g.Arg(spawn, 3)), ("leak", g.Arg(spawn, 4)), ("waypoint", g.I(1)), ("alive", g.B(true)),
                    ("dying", g.B(false)),
                }),
                g.SetLocalPos(null, g.LocalPos(g.Child(Path(), g.I(0)))),
                g.SetActive(Inner(), g.B(true)),
                g.SetM(typeof(Transform), nameof(Transform.localScale), Inner(), g.Literal(Vector3.one)),
                g.SetM(typeof(Transform), nameof(Transform.localScale), HpFill(), g.Literal(Vector3.one)),
                g.SetM(typeof(Transform), nameof(Transform.localRotation), Turn(), g.Look(g.Literal(Vector3.right))),
                g.Invoke(typeof(Animation), nameof(Animation.Play)));

            // Update: walk / die
            g.Row(400f);
            var update = g.Add(new Update());
            var seq = g.Sequence(3);
            GraphBuilder.Flow(update.trigger, seq.enter);
            // [2] burning: flames shown until burnUntil (Renderer.enabled = visibility only, the fire stays unselectable).
            // Animated for free by the Walk clip; kills and Park reset burnUntil, so it goes out with them.
            // The HP bar faces the active camera (viewers orbit freely). Only the World root above it is turned, so the
            // local rotation is the camera rotation undone by the World yaw; the exporter shares this value between enemies.
            var faceCamera = g.GenericMul(g.Literal(Quaternion.Inverse(Quaternion.Euler(0f, TD.WorldYaw, 0f))),
                g.MainCamera(typeof(Transform), nameof(Transform.rotation)));
            g.Chain(seq.multiOutputs[2],
                g.SetM(typeof(Renderer), nameof(Renderer.enabled), Fire(), g.Less(g.Time(), g.Get("burnUntil"))),
                g.SetM(typeof(Transform), nameof(Transform.localRotation), HpBar(), faceCamera));

            g.Row(600f);
            var walk = g.If(seq.multiOutputs[0], g.Get("alive"));
            var target = g.LocalPos(g.Child(Path(), g.Get("waypoint")));
            var position = g.LocalPos(null);
            var delta = g.Vec3Sub(target, position);
            var distance = g.Property(typeof(Vector3), nameof(Vector3.magnitude), delta);
            var step = g.Mul(g.Get("speed"), g.DeltaTime());
            var arrive = g.If(walk.ifTrue, g.LessOrEqual(distance, step));
            // reached the waypoint: next one, or leak at the keep
            g.Row(800f);
            var next = g.Chain(arrive.ifTrue,
                g.SetLocalPos(null, target),
                g.Set("waypoint", g.IAdd(g.Get("waypoint"), 1)));
            var atKeep = g.If(next, g.GreaterOrEqual(g.Get("waypoint"), TD.PathCells.Length));
            g.Chain(atKeep.ifTrue,
                g.Set("alive", g.B(false)),
                g.Send(GameManager(), "EnemyLeaked", g.Get("leak")),
                g.Send(null, "Park"));
            // on the way: step towards the waypoint, face it
            g.Row(1000f);
            g.Chain(arrive.ifFalse,
                g.SetLocalPos(null, g.Vec3Add(position, g.GenericMul(delta, g.Div(step, distance)))),
                g.SetM(typeof(Transform), nameof(Transform.localRotation), Turn(), g.Look(delta)));

            // dying: shrink, then park
            g.Row(1200f);
            var dying = g.If(seq.multiOutputs[1], g.Get("dying"));
            var shrink = g.Max(g.Sub(1f, g.Div(g.Get("dyingTime"), DeathTime)), g.F(0.01f));
            var dyingChain = g.Chain(dying.ifTrue,
                g.Set("dyingTime", g.Sum(g.Get("dyingTime"), g.DeltaTime())),
                g.SetM(typeof(Transform), nameof(Transform.localScale), Inner(), g.Vec3(shrink, shrink, shrink)));
            var dead = g.If(dyingChain, g.GreaterOrEqual(g.Get("dyingTime"), DeathTime));
            g.Chain(dead.ifTrue, g.Set("dying", g.B(false)), g.Send(null, "Park"));

            // Hit(damage, armorFactor, burnUntil): armor reduces arrow damage (never below 25%); flame bursts set burnUntil
            g.Row(1500f);
            var hit = g.Receive("Hit", 3);
            var hitAlive = g.If(hit.trigger, g.Get("alive"));
            var damage = g.Max(g.Sub(g.Arg(hit, 0), g.Mul(g.Get("armor"), g.Arg(hit, 1))), g.Mul(g.Arg(hit, 0), TD.MinDamageFraction));
            var fraction = g.Max(g.Div(g.Get("hp"), g.Get("maxHp")), g.F(0.001f));
            var hitChain = g.Chain(hitAlive.ifTrue,
                g.SetMany(new[] { ("hp", g.Sub(g.Get("hp"), damage)), ("burnUntil", g.Max(g.Get("burnUntil"), g.Arg(hit, 2))) }),
                g.SetM(typeof(Transform), nameof(Transform.localScale), HpFill(), g.Vec3(fraction, g.F(1f), g.F(1f))));
            var killed = g.If(hitChain, g.LessOrEqual(g.Get("hp"), g.F(0f)));
            g.Chain(killed.ifTrue,
                g.SetMany(new[] { ("alive", g.B(false)), ("dying", g.B(true)), ("dyingTime", g.F(0f)), ("burnUntil", g.F(0f)) }),
                g.Send(GameManager(), "EnemyKilled", g.Get("bounty")));

            // Park: wait far below the map until the next Spawn
            g.Row(1800f);
            var park = g.Receive("Park", 0);
            g.Chain(park.trigger,
                g.SetMany(new[] { ("alive", g.B(false)), ("dying", g.B(false)), ("burnUntil", g.F(0f)) }),
                g.SetLocalPos(null, g.Literal(new Vector3(0f, TD.ParkY, 0f))),
                g.SetActive(Inner(), g.B(false)),
                g.Invoke(typeof(Animation), nameof(Animation.Stop)));
            return g.graph;
        }

        #endregion

        #region Towers

        private static FlowGraph BuildTower(int kind, Subgraphs s)
        {
            var g = new TG();
            g.Declare("built", false);
            g.Declare("level", 1);
            g.Declare("spent", 0);
            g.Declare("poolIndex", 0);
            g.Declare("cooldown", 0f);
            g.Declare("target", 0);
            g.Declare("flying", false);
            g.Declare("flightTime", 0f);
            g.Declare("shotStart", Vector3.zero);
            g.Declare("shotEnd", Vector3.zero);
            g.Declare("boomTime", 1f);
            g.Declare("burstTime", 0f);
            bool arrow = kind == 0, cannon = kind == 1, flame = kind == 2;

            ValueOutput Body() => g.Child(null, g.I(0));
            ValueOutput Mine(int child) => g.Child(Body(), g.I(child));
            ValueOutput GameManager() => g.SceneVar("GameManager");
            ValueOutput PerLevel(float[] values) =>
                g.Select(g.Eq(g.Get("level"), g.I(1)), g.F(values[0]), g.Select(g.Eq(g.Get("level"), g.I(2)), g.F(values[1]), g.F(values[2])));
            ValueOutput Range() => flame ? PerLevel(TD.FlameRange) : g.F(arrow ? TD.ArrowRange : TD.CannonRange);
            ValueOutput Rate() => arrow ? PerLevel(TD.ArrowRate) : g.F(cannon ? TD.CannonRate : TD.FlameRate);
            ValueOutput Damage() => cannon ? PerLevel(TD.CannonDamage) : g.F(arrow ? TD.ArrowDamage : TD.FlameDamage);
            TriggerCustomEvent Report() => g.Send(GameManager(), "TowerClicked", g.Get("poolIndex"), g.Get("level"), g.Get("spent"), Range());

            // Build(tile position, poolIndex, cost)
            g.Row(0f);
            var build = g.Receive("Build", 3);
            var units = new List<IUnit>
            {
                g.SetMany(new[]
                {
                    ("poolIndex", g.Arg(build, 1)), ("spent", g.Arg(build, 2)), ("level", g.I(1)),
                    ("built", g.B(true)), ("cooldown", g.F(0.4f)), ("flying", g.B(false)), ("burstTime", g.F(0f)),
                }),
                g.SetLocalPos(null, g.Arg(build, 0)),
                g.SetActive(Body(), g.B(true)),
                g.SetActive(Mine(TD.ChildLevel2), g.B(false)),
                g.SetActive(Mine(TD.ChildLevel3), g.B(false)),
            };
            if (!flame) units.Add(g.SetActive(Mine(TD.ChildProjectile), g.B(false)));
            if (cannon) units.Add(g.SetActive(Mine(TD.ChildExplosion), g.B(false)));
            // the burst ring lies over the tiles: hidden by scale (not visibility), so it stays unselectable and
            // never catches the clicks meant for the tiles below
            // (parked towers hide it by visibility: viewers frame their camera on all visible meshes)
            if (flame) units.Add(g.SetM(typeof(Transform), nameof(Transform.localScale), Mine(TD.ChildProjectile), g.Literal(Vector3.one * TD.Hidden)));
            if (flame) units.Add(g.Unselectable(Mine(TD.ChildProjectile)));
            units.Add(g.Sub(s.popIn));
            g.Chain(build.trigger, units.ToArray());

            // Upgrade(cost): level 2 / 3 markers, stats follow the level
            g.Row(300f);
            var upgrade = g.Receive("Upgrade", 1);
            var canUpgrade = g.If(upgrade.trigger, g.And(g.Get("built"), g.Less(g.Get("level"), g.I(3))));
            g.Chain(canUpgrade.ifTrue,
                g.SetMany(new[] { ("level", g.IAdd(g.Get("level"), 1)), ("spent", g.IAdd(g.Get("spent"), g.Arg(upgrade, 0))) }),
                g.SetActive(Mine(TD.ChildLevel2), g.GreaterOrEqual(g.Get("level"), 2)),
                g.SetActive(Mine(TD.ChildLevel3), g.GreaterOrEqual(g.Get("level"), 3)),
                g.Sub(s.popIn),
                Report());

            // Sell: park and hide the Body (the tile counts as free again: no built tower stands on it).
            // Level markers and shots inside are reset by the next Build.
            g.Row(600f);
            var sell = g.Receive("Sell", 0);
            g.Chain(sell.trigger,
                g.SetMany(new[] { ("built", g.B(false)), ("flying", g.B(false)), ("burstTime", g.F(0f)) }),
                g.SetLocalPos(null, g.Literal(new Vector3(0f, TD.ParkY, 0f))),
                g.SetActive(Body(), g.B(false)));

            // click: select this tower (GameManager shows upgrade / sell)
            g.Row(900f);
            var click = g.Add(new OnPointerClick());
            var clickBuilt = g.If(click.trigger, g.Get("built"));
            g.Chain(clickBuilt.ifTrue, Report());

            // Update
            g.Row(1200f);
            var update = g.Add(new Update());
            var seq = g.Sequence(3);
            GraphBuilder.Flow(update.trigger, seq.enter);

            // [0] cooldown -> find the nearest enemy in range -> fire
            g.Row(1400f);
            var active = g.If(seq.multiOutputs[0], g.Get("built"));
            var tick = g.Chain(active.ifTrue, g.Set("cooldown", g.Sub(g.Get("cooldown"), g.DeltaTime())));
            var ready = g.If(tick, g.LessOrEqual(g.Get("cooldown"), g.F(0f)));
            // the target search runs once in the GameManager (FindTarget), which answers with Fire(enemy index)
            // when an enemy is in range; until then the tower asks again every 0.1 s
            g.Chain(ready.ifTrue,
                g.Set("cooldown", g.F(0.1f)),
                g.Send(GameManager(), "FindTarget", g.LocalPos(null), Range(), g.Get("poolIndex")));
            g.Row(1600f);
            var fireEvent = g.Receive("Fire", 1);
            var fire = g.Chain(fireEvent.trigger,
                g.SetMany(new[] { ("cooldown", Rate()), ("target", g.Arg(fireEvent, 0)) }));
            var enemy = g.Child(g.SceneVar("Enemies"), g.Get("target"));
            var toEnemy = g.Vec3Sub(g.LocalPos(enemy), g.LocalPos(null));

            if (flame)
            {
                // burst of fire around the tower, damages everything in range
                // HitArea(center, radius, damage, armorFactor, burnUntil) runs in the GameManager; burnUntil sets them on fire
                g.Chain(fire, g.Set("burstTime", g.F(TD.FlameBurst)),
                    g.Send(GameManager(), "HitArea", g.LocalPos(null), Range(), g.F(TD.FlameDamage), g.F(0f), g.Sum(g.Time(), TD.BurnTime)));

                // [1] the core flickers, [2] the burst ring is shown while burning
                g.Row(1900f);
                var flicker = g.Sum(g.Mul(g.Mathf1(nameof(Mathf.Sin), g.Sum(g.Mul(g.Time(), 14f), g.Get("poolIndex"))), 0.15f), 1f);
                g.Chain(seq.multiOutputs[1],
                    g.SetM(typeof(Transform), nameof(Transform.localScale), Mine(TD.ChildTop), g.Vec3(g.F(1f), flicker, g.F(1f))));
                g.Row(2100f);
                var burning = g.If(seq.multiOutputs[2], g.Greater(g.Get("burstTime"), g.F(-1f)));
                var ring = g.Mul(Range(), g.Sum(g.Mul(g.Mathf1(nameof(Mathf.Sin), g.Mul(g.Time(), 25f)), 0.06f), 1f));
                var showBurst = g.And(g.Get("built"), g.Greater(g.Get("burstTime"), g.F(0f)));
                g.Chain(burning.ifTrue,
                    g.Set("burstTime", g.Sub(g.Get("burstTime"), g.DeltaTime())),
                    g.SetM(typeof(Transform), nameof(Transform.localScale), Mine(TD.ChildProjectile),
                        g.Select(showBurst, g.Vec3(ring, g.F(1f), ring), g.Literal(Vector3.one * TD.Hidden))));
                return g.graph;
            }

            // arrow / cannon: aim the top, launch the projectile (child of the tower, local coordinates)
            var topHeight = arrow ? TD.ArrowTopHeight : TD.CannonTopHeight;
            var start = g.Vec3Add(g.Literal(new Vector3(0f, topHeight, 0f)), g.GenericMul(g.Normalize3(toEnemy), g.F(0.45f)));
            var end = g.Vec3Add(toEnemy, g.Literal(new Vector3(0f, arrow ? 0.5f : 0.2f, 0f)));
            var projectile = Mine(TD.ChildProjectile);
            // the projectile takes the top's heading (same value, the exporter shares it): arrows fly level
            var aim = g.Look(toEnemy);
            g.Chain(fire,
                g.SetM(typeof(Transform), nameof(Transform.localRotation), Mine(TD.ChildTop), aim),
                g.SetMany(new[] { ("shotStart", start), ("shotEnd", end), ("flightTime", g.F(0f)), ("flying", g.B(true)) }),
                g.SetLocalPos(projectile, g.Get("shotStart")),
                g.SetM(typeof(Transform), nameof(Transform.localRotation), projectile, aim),
                g.SetActive(projectile, g.B(true)));

            // [1] projectile flight (the cannonball flies an arc), hit on arrival
            g.Row(1900f);
            var flying = g.If(seq.multiOutputs[1], g.Get("flying"));
            var t = g.Min(g.Get("flightTime"), g.F(1f));
            var along = g.Vec3Add(g.Get("shotStart"), g.GenericMul(g.Vec3Sub(g.Get("shotEnd"), g.Get("shotStart")), t));
            var position = cannon
                ? g.Vec3Add(along, g.Vec3(g.F(0f), g.Mul(g.Mul(t, g.Sub(1f, t)), 4f * TD.CannonArc), g.F(0f)))
                : along;
            var flight = g.Chain(flying.ifTrue,
                g.Set("flightTime", g.Sum(g.Get("flightTime"), g.Div(g.DeltaTime(), arrow ? TD.ArrowFlight : TD.CannonFlight))),
                g.SetLocalPos(projectile, position));
            var arrived = g.If(flight, g.GreaterOrEqual(g.Get("flightTime"), 1f));
            var impact = g.Chain(arrived.ifTrue, g.Set("flying", g.B(false)), g.SetActive(Mine(TD.ChildProjectile), g.B(false)));
            if (arrow)
            {
                g.Chain(impact, g.Send(g.Child(g.SceneVar("Enemies"), g.Get("target")), "Hit", g.F(TD.ArrowDamage), g.F(1f), g.F(0f)));
                return g.graph;
            }

            // cannon: explosion + splash damage
            var splash = g.Send(GameManager(), "HitArea", g.Vec3Add(g.LocalPos(null), g.Get("shotEnd")), g.F(TD.CannonSplash), Damage(), g.F(0f), g.F(0f));
            var explosion = Mine(TD.ChildExplosion);
            g.Chain(impact,
                g.SetLocalPos(explosion, g.Get("shotEnd")),
                g.SetM(typeof(Transform), nameof(Transform.localScale), explosion, g.Literal(Vector3.one * 0.3f)),
                g.SetActive(explosion, g.B(true)),
                g.Unselectable(Mine(TD.ChildExplosion)),
                g.Set("boomTime", g.F(0f)),
                splash);

            // [2] explosion grows and disappears
            g.Row(2200f);
            var booming = g.If(seq.multiOutputs[2], g.Less(g.Get("boomTime"), g.F(1f)));
            var size = g.Sum(g.Mul(g.Get("boomTime"), 1.4f), 0.3f);
            var boom = g.Chain(booming.ifTrue,
                g.Set("boomTime", g.Sum(g.Get("boomTime"), g.Div(g.DeltaTime(), 0.35f))),
                g.SetM(typeof(Transform), nameof(Transform.localScale), explosion, g.Vec3(size, size, size)));
            var boomDone = g.If(boom, g.GreaterOrEqual(g.Get("boomTime"), 1f));
            g.Chain(boomDone.ifTrue, g.SetActive(Mine(TD.ChildExplosion), g.B(false)));
            return g.graph;
        }

        #endregion

        #region Tile

        private static FlowGraph BuildTile()
        {
            // hover only: report the tile position (clicks bubble up to the Tiles graph, see BuildTileGrid)
            var g = new TG();
            var hover = g.Add(new OnPointerEnter());
            g.Chain(hover.trigger, g.Send(g.SceneVar("GameManager"), "TileHover", g.LocalPos(null)));
            return g.graph;
        }

        /// <summary>
        /// One click handler for all tiles, on their parent: clicks on a tile bubble up to the nearest handler
        /// (Unity's ExecuteHierarchy / KHR_node_selectability propagation), the hit tile reports its position.
        /// </summary>
        private static FlowGraph BuildTileGrid()
        {
            var g = new TG();
            var click = g.Add(new OnPointerClick());
            var hit = g.GetM(typeof(RaycastResult), nameof(RaycastResult.gameObject),
                g.GetM(typeof(PointerEventData), nameof(PointerEventData.pointerCurrentRaycast), click.data));
            g.Chain(click.trigger, g.Send(g.SceneVar("GameManager"), "TileClicked", g.LocalPos(hit)));
            return g.graph;
        }

        #endregion

        #region GameManager

        private static FlowGraph BuildGameManager(Refs r, Subgraphs s)
        {
            var g = new TG();
            g.Declare("gold", TD.StartGold);
            g.Declare("lives", TD.StartLives);
            g.Declare("score", 0);
            g.Declare("wave", 0);
            g.Declare("state", 0);          // 0 build / break countdown, 1 wave running, 2 game over
            g.Declare("countdown", TD.FirstBuildTime);
            g.Declare("spawnTimer", 0f);
            g.Declare("spawnCount", 0);
            g.Declare("spawnKind", 0);
            g.Declare("alive", 0);
            g.Declare("hpScale", 1f);
            for (int k = 0; k < 3; k++)
            {
                g.Declare("left" + k, 0);   // enemies of kind k still to spawn this wave
                g.Declare("next" + k, 0);   // next pool slot of kind k
                g.Declare("built" + k, 0);  // built towers of kind k (card counter "built / pool size")
            }
            g.Declare("selType", -1);       // tower card picked for building (-1 none)
            g.Declare("gridShown", true);
            g.Declare("tileTaken", false);   // tiles are visible in the scene file; the first Refresh hides them
            g.Declare("selTower", -1);      // selected built tower (index in Towers, -1 none)
            g.Declare("selKind", 0);
            g.Declare("selLevel", 1);
            g.Declare("selSpent", 0);
            g.Declare("foundTower", -1);
            g.Declare("tip", -1);           // shown tooltip (child of Hud/Tooltips, TD.TipNames order; -1 none)
            g.Declare("tipFrom", -1);       // the hovered HUD element that showed it (its TD.Tip* constant)

            ValueOutput Static(Transform t) => g.Literal(t);
            ValueOutput Kind3(ValueOutput kind, float a, float b, float c) =>
                g.Select(g.Eq(kind, g.I(0)), g.F(a), g.Select(g.Eq(kind, g.I(1)), g.F(b), g.F(c)));
            ValueOutput Kind3I(ValueOutput kind, int a, int b, int c) =>
                g.Select(g.Eq(kind, g.I(0)), g.I(a), g.Select(g.Eq(kind, g.I(1)), g.I(b), g.I(c)));
            ValueOutput Cost(ValueOutput kind) => Kind3I(kind, TD.TowerCost[0], TD.TowerCost[1], TD.TowerCost[2]);
            ValueOutput UpgradeCost() => g.Select(g.Eq(g.Get("selLevel"), g.I(1)),
                Kind3I(g.Get("selKind"), TD.UpgradeCost[0][0], TD.UpgradeCost[1][0], TD.UpgradeCost[2][0]),
                Kind3I(g.Get("selKind"), TD.UpgradeCost[0][1], TD.UpgradeCost[1][1], TD.UpgradeCost[2][1]));
            ValueOutput TotalLeft() => g.IAdd(g.IAdd(g.Get("left0"), g.Get("left1")), g.Get("left2"));
            ValueOutput NotOver() => g.Not(g.Eq(g.Get("state"), g.I(2)));
            ValueOutput Add(string variable, ValueOutput amount) => g.IAdd(g.Get(variable), amount);
            ValueOutput Sub(string variable, ValueOutput amount) => g.ISub(g.Get(variable), amount);
            // built0..2 += delta for the tower kind given
            IUnit CountBuilt(ValueOutput kind, int delta) => g.SetMany(Enumerable.Range(0, 3)
                .Select(k => ("built" + k, Add("built" + k, g.Select(g.Eq(kind, g.I(k)), g.I(delta), g.I(0))))).ToArray());
            TriggerCustomEvent Self(string name, params ValueOutput[] args) => g.Send(null, name, args);
            // the upgrade button's tooltip: the selected tower's next level (or fully upgraded)
            ValueOutput UpgradeTip() => g.Select(g.GreaterOrEqual(g.Get("selLevel"), 3), g.I(TD.TipUpgradeMax),
                g.IAdd(g.IAdd(g.GenericMul(g.Get("selKind"), g.I(2)), g.Get("selLevel")), TD.TipUpgrade - 1));
            ValueOutput Tooltip(ValueOutput index) => g.Child(Static(r.tooltips), index);
            ValueOutput RingY(ValueOutput position) => g.Vec3Add(position, g.Literal(Vector3.up * 0.12f));

            // ---------------- Start / Restart ----------------
            g.Row(0f);
            // the map decoration (trees, keep, portal) must not catch clicks meant for the tiles
            var startUnits = new List<IUnit> { g.Unselectable(g.Literal(r.mapCollider)) };
            foreach (var flag in r.flags)
                startUnits.Add(g.InvokeOn(flag, nameof(Animation.Play)));   // Needle flags wave forever
            startUnits.Add(Self("Restart"));
            g.Chain(g.Add(new Start()).trigger, startUnits.ToArray());
            var restart = g.Receive("Restart", 0);
            var parkAll = g.Loop(TD.EnemyCount);
            var parkEnemy = g.Child(Static(r.enemies), parkAll.currentIndex);
            // the burn flames are hidden by visibility only: keep them from catching clicks / hover in glTF viewers
            g.Chain(parkAll.body, g.Send(parkEnemy, "Park"), g.Unselectable(g.Child(g.Child(parkEnemy, g.I(0)), g.I(TD.ChildFire))));
            var sellAll = g.Loop(TD.TowerCount);
            g.Chain(sellAll.body, g.Send(g.Child(Static(r.towers), sellAll.currentIndex), "Sell"));
            var reset = g.SetMany(new[]
            {
                ("gold", g.I(TD.StartGold)), ("lives", g.I(TD.StartLives)), ("score", g.I(0)), ("wave", g.I(0)), ("state", g.I(0)),
                ("countdown", g.F(TD.FirstBuildTime)), ("alive", g.I(0)), ("left0", g.I(0)), ("left1", g.I(0)), ("left2", g.I(0)),
                ("selType", g.I(-1)), ("selTower", g.I(-1)), ("built0", g.I(0)), ("built1", g.I(0)), ("built2", g.I(0)),
            });
            var hide = g.Sequence(1);
            g.Chain(hide.multiOutputs[0],
                g.SetActive(Static(r.gameOver), g.B(false)),
                g.SetActive(Static(r.selectionPanel), g.B(false)),
                g.SetActive(Static(r.highlight), g.B(false)),
                g.SetActive(Static(r.rangeRing), g.B(false)),
                g.SetActive(Static(r.nextWave), g.B(true)),
                Self("Refresh"),
                Self("RefreshCountdown"));
            g.FanOut(restart.trigger, new List<ControlInput> { reset.controlInputs.First(), parkAll.enter, sellAll.enter, hide.enter });

            // ---------------- Update ----------------
            g.Row(400f);
            var update = g.Add(new Update());
            var updateSeq = g.Sequence(3);
            GraphBuilder.Flow(update.trigger, updateSeq.enter);
            // HUD: follows the active camera (the viewer's camera in glTF viewers). It sits at twice the near plane
            // distance, scaled to the vertical field of view, and shrinks on screens narrower than the HUD layout.
            var near = g.MainCamera(typeof(Camera), nameof(Camera.nearClipPlane));
            var hudDistance = g.Mul(near, 2f);
            var halfHeight = g.Mul(g.Mathf1(nameof(Mathf.Tan), g.Mul(g.MainCamera(typeof(Camera), nameof(Camera.fieldOfView)), 0.5f * Mathf.Deg2Rad)), hudDistance);
            var hudScale = g.Mul(halfHeight, g.Min(g.Div(g.MainCamera(typeof(Camera), nameof(Camera.aspect)), TD.HudAspect), g.F(1f)));
            g.Chain(updateSeq.multiOutputs[0],
                g.SetM(typeof(Transform), nameof(Transform.localPosition), Static(r.hudFollow), g.MainCamera(typeof(Transform), nameof(Transform.position))),
                g.SetM(typeof(Transform), nameof(Transform.localRotation), Static(r.hudFollow), g.MainCamera(typeof(Transform), nameof(Transform.rotation))),
                g.SetM(typeof(Transform), nameof(Transform.localPosition), Static(r.hudAnchor), g.Vec3(g.F(0f), g.F(0f), hudDistance)),
                g.SetM(typeof(Transform), nameof(Transform.localScale), Static(r.hudAnchor), g.Vec3(hudScale, hudScale, hudScale)));
            // portal swirls spin against each other
            var spin = new List<IUnit>
            {
                g.SetM(typeof(Transform), nameof(Transform.localRotation), Static(r.portalSwirl),
                    g.Euler(g.Mul(g.Time(), TD.SwirlSpeed), g.F(0f), g.F(0f))),
            };
            if (r.portalSwirlFront)
                spin.Add(g.SetM(typeof(Transform), nameof(Transform.localRotation), Static(r.portalSwirlFront),
                    g.Euler(g.Mul(g.Time(), TD.SwirlFrontSpeed), g.F(0f), g.F(0f))));
            g.Chain(updateSeq.multiOutputs[1], spin.ToArray());
            var state = g.Switch(g.Get("state"), 0, 1);
            GraphBuilder.Flow(updateSeq.multiOutputs[2], state.enter);
            // state 0: build phase / break countdown
            var counting = g.Chain(g.Branch(state, 0),
                g.Set("countdown", g.Max(g.Sub(g.Get("countdown"), g.DeltaTime()), g.F(0f))),
                Self("RefreshCountdown"));
            var countdownDone = g.If(counting, g.LessOrEqual(g.Get("countdown"), g.F(0f)));
            g.Chain(countdownDone.ifTrue, Self("StartWave"));
            // state 1: spawn, then check for the end of the wave
            g.Row(600f);
            var waveSeq = g.Sequence(2);
            GraphBuilder.Flow(g.Branch(state, 1), waveSeq.enter);
            var spawnTick = g.Chain(waveSeq.multiOutputs[0], g.Set("spawnTimer", g.Sub(g.Get("spawnTimer"), g.DeltaTime())));
            var spawnNow = g.If(spawnTick, g.And(g.LessOrEqual(g.Get("spawnTimer"), g.F(0f)), g.Greater(TotalLeft(), g.I(0))));
            g.Chain(spawnNow.ifTrue, g.Set("spawnTimer", g.F(TD.SpawnInterval)), Self("SpawnNext"));
            var cleared = g.If(waveSeq.multiOutputs[1], g.And(g.Eq(TotalLeft(), g.I(0)), g.LessOrEqual(g.Get("alive"), g.I(0))));
            g.Chain(cleared.ifTrue, Self("WaveCleared"));

            // ---------------- Waves ----------------
            g.Row(900f);
            var startWave = g.Receive("StartWave", 0);
            var w = g.Get("wave");
            g.Chain(startWave.trigger,
                g.Set("wave", g.IAdd(g.Get("wave"), 1)),
                g.SetMany(new[]
                {
                    ("left0", g.IMin(g.IAdd(g.GenericMul(w, g.I(2)), 4), TD.EnemyPool[0])),
                    ("left1", g.IMin(g.IAdd(w, -1), TD.EnemyPool[1])),
                    ("left2", g.IMin(g.IntDiv(w, g.I(3)), TD.EnemyPool[2])),
                    ("hpScale", g.Sum(g.Mul(g.Sub(w, 1f), TD.HpPerWave), 1f)),
                    ("spawnTimer", g.F(0f)), ("spawnCount", g.I(0)), ("state", g.I(1)), ("countdown", g.F(0f)),
                }),
                g.SetActive(Static(r.nextWave), g.B(false)),
                Self("Refresh"));

            g.Row(1100f);
            var waveCleared = g.Receive("WaveCleared", 0);
            g.Chain(waveCleared.trigger,
                g.SetMany(new[]
                {
                    ("score", Add("score", g.GenericMul(g.Get("wave"), g.I(TD.WaveScore)))),
                    ("gold", Add("gold", g.IAdd(g.GenericMul(g.Get("wave"), g.I(TD.WaveBonusPerWave)), TD.WaveBonusBase))),
                    ("state", g.I(0)), ("countdown", g.F(TD.BreakTime)),
                }),
                g.SetActive(Static(r.nextWave), g.B(true)),
                Self("Refresh"));

            // SKIP (beside the countdown, hidden with it outside the break): start the next wave now, the remaining
            // seconds are paid out as gold
            g.Row(1250f);
            var nextWave = g.If(g.OnClick(r.buttonSkip.gameObject).trigger, g.Eq(g.Get("state"), g.I(0)));
            g.Chain(nextWave.ifTrue,
                g.Set("gold", Add("gold", g.FloorToInt(g.Get("countdown")))),
                Self("StartWave"));

            // SpawnNext: pick the kind (a tank every 4th, Klaus every 3rd spawn while there are some left), then the
            // next pooled enemy of that kind if it is free (parked)
            g.Row(1400f);
            var spawnNext = g.Receive("SpawnNext", 0);
            var count = g.Get("spawnCount");
            var tankTurn = g.And(g.Greater(g.Get("left2"), g.I(0)), g.Eq(g.IntMod(count, 4), g.I(3)));
            var cactusTurn = g.And(g.Greater(g.Get("left1"), g.I(0)), g.Eq(g.IntMod(count, 3), g.I(1)));
            var fallback = g.Select(g.Greater(g.Get("left0"), g.I(0)), g.I(0), g.Select(g.Greater(g.Get("left1"), g.I(0)), g.I(1), g.I(2)));
            var kindSwitch = g.Switch(g.Get("spawnKind"), 0, 1, 2);
            g.Chain(spawnNext.trigger, g.Set("spawnKind", g.Select(tankTurn, g.I(2), g.Select(cactusTurn, g.I(1), fallback))), kindSwitch);
            for (int kind = 0; kind < 3; kind++)
            {
                g.Row(1600f + kind * 250f);
                var slot = g.IAdd(g.Get("next" + kind), TD.EnemyPoolStart(kind));
                var enemy = g.Child(Static(r.enemies), slot);
                var free = g.If(g.Branch(kindSwitch, kind),
                    g.Less(g.Property(typeof(Vector3), "y", g.LocalPos(enemy)), g.F(TD.ParkedBelow)));
                var nextSlot = g.IntMod(g.IAdd(g.Get("next" + kind), 1), TD.EnemyPool[kind]);
                g.Chain(free.ifTrue,
                    g.Send(g.Child(Static(r.enemies), slot), "Spawn",
                        g.Mul(g.Get("hpScale"), TD.EnemyHp[kind]), g.F(TD.EnemySpeed[kind]), g.F(TD.EnemyArmor[kind]),
                        g.I(TD.EnemyBounty[kind]), g.I(TD.EnemyLeak[kind])),
                    g.SetMany(new[]
                    {
                        ("alive", Add("alive", g.I(1))), ("left" + kind, Sub("left" + kind, g.I(1))),
                        ("spawnCount", Add("spawnCount", g.I(1))), ("next" + kind, nextSlot),
                    }));
                // still busy (e.g. a NEXT WAVE overlap): try the next slot on the next spawn tick
                g.Chain(free.ifFalse, g.Set("next" + kind, g.IntMod(g.IAdd(g.Get("next" + kind), 1), TD.EnemyPool[kind])));
            }

            // ---------------- Enemy reports ----------------
            g.Row(2400f);
            var killed = g.Receive("EnemyKilled", 1);
            g.Chain(killed.trigger,
                g.SetMany(new[]
                {
                    ("gold", Add("gold", g.Arg(killed, 0))),
                    ("score", Add("score", g.GenericMul(g.Arg(killed, 0), g.Get("wave")))),
                    ("alive", Sub("alive", g.I(1))),
                }),
                Self("Refresh"));

            g.Row(2600f);
            var leaked = g.Receive("EnemyLeaked", 1);
            var lost = g.If(
                // never below 0: enemies that are still on the road keep leaking after game over
                g.Chain(leaked.trigger, g.SetMany(new[]
                {
                    ("lives", g.Select(g.Greater(g.Get("lives"), g.Arg(leaked, 0)), Sub("lives", g.Arg(leaked, 0)), g.I(0))),
                    ("alive", Sub("alive", g.I(1))),
                })),
                g.And(g.LessOrEqual(g.Get("lives"), g.I(0)), NotOver()));
            g.Chain(lost.ifTrue,
                g.SetMany(new[] { ("lives", g.I(0)), ("state", g.I(2)), ("selType", g.I(-1)), ("selTower", g.I(-1)) }),
                g.SetActive(Static(r.gameOver), g.B(true)),
                g.SetActive(Static(r.nextWave), g.B(false)),
                g.SetActive(Static(r.selectionPanel), g.B(false)),
                g.SetActive(Static(r.highlight), g.B(false)),
                g.SetActive(Static(r.rangeRing), g.B(false)),
                Self("Refresh"));
            g.Chain(lost.ifFalse, Self("Refresh"));

            // ---------------- Build menu ----------------
            for (int k = 0; k < 3; k++)
            {
                g.Row(2900f + k * 150f);
                var card = g.If(g.OnClick(r.cards[k].gameObject).trigger, NotOver());
                g.Chain(card.ifTrue,
                    g.SetMany(new[] { ("selType", g.Select(g.Eq(g.Get("selType"), g.I(k)), g.I(-1), g.I(k))), ("selTower", g.I(-1)) }),
                    g.SetActive(Static(r.selectionPanel), g.B(false)),
                    g.SetActive(Static(r.rangeRing), g.B(false)),
                    g.SetActive(Static(r.highlight), g.B(false)),
                    Self("Refresh"));
            }

            // A tile is taken when a built tower stands on it (parked towers wait far below the map): scans the
            // tower pool and leaves the answer in "tileTaken". No per-tile state, so the tiles only report positions.
            For TakenScan(ValueOutput tilePos)
            {
                var scan = g.Loop(TD.TowerCount);
                var here = g.If(scan.body, g.Less(g.SqrDistance(g.LocalPos(g.Child(Static(r.towers), scan.currentIndex)), tilePos), g.F(0.01f)));
                g.Chain(here.ifTrue, g.Set("tileTaken", g.B(true)));
                return scan;
            }

            // ---------------- Services for the towers (one copy instead of one per tower) ----------------
            // FindTarget(origin, range, tower index): the nearest enemy in range -> Fire(enemy index) to that tower
            g.Row(3000f);
            var findTarget = g.Receive("FindTarget", 3);
            var find = g.Sub(s.findTarget);
            GraphBuilder.Value(g.Arg(findTarget, 0), find.valueInputs["origin"]);
            GraphBuilder.Value(g.Arg(findTarget, 1), find.valueInputs["range"]);
            GraphBuilder.Flow(findTarget.trigger, find.controlInputs["enter"]);
            var found = g.If(find.controlOutputs["exit"], find.valueOutputs["found"]);
            g.Chain(found.ifTrue, g.Send(g.Child(Static(r.towers), g.Arg(findTarget, 2)), "Fire", find.valueOutputs["index"]));
            // HitArea(center, radius, damage, armorFactor, burnUntil): Hit to every enemy within radius
            g.Row(3200f);
            var hitArea = g.Receive("HitArea", 5);
            var hitAll = g.Sub(s.hitInRadius);
            string[] hitInputs = { "center", "radius", "damage", "armorFactor", "burnUntil" };
            for (int i = 0; i < hitInputs.Length; i++)
                GraphBuilder.Value(g.Arg(hitArea, i), hitAll.valueInputs[hitInputs[i]]);
            GraphBuilder.Flow(hitArea.trigger, hitAll.controlInputs["enter"]);

            // TileHover(tile position): green / red highlight + range preview while a card is picked
            g.Row(3400f);
            var hover = g.Receive("TileHover", 1);
            var showHover = g.If(hover.trigger, g.And(g.GreaterOrEqual(g.Get("selType"), 0), NotOver()));
            var hoverTile = g.Arg(hover, 0);
            var hoverScan = TakenScan(hoverTile);
            g.Chain(showHover.ifTrue, g.Set("tileTaken", g.B(false)), hoverScan);
            var canBuild = g.And(g.Not(g.Get("tileTaken")), g.GreaterOrEqual(g.Get("gold"), Cost(g.Get("selType"))));
            var previewRange = Kind3(g.Get("selType"), TD.ArrowRange, TD.CannonRange, TD.FlameRange[0]);
            g.Chain(hoverScan.exit,
                g.SetLocalPos(Static(r.highlight), hoverTile),
                g.SetActive(Static(r.highlightOk), canBuild),
                g.SetActive(Static(r.highlightBad), g.Not(canBuild)),
                g.SetActive(Static(r.highlight), g.B(true)),
                g.Unselectable(g.Literal(r.highlightCollider)),
                g.SetLocalPos(Static(r.rangeRing), RingY(hoverTile)),
                g.SetM(typeof(Transform), nameof(Transform.localScale), Static(r.rangeRing), g.Vec3(previewRange, g.F(1f), previewRange)),
                g.SetActive(Static(r.rangeRing), g.B(true)),
                g.Unselectable(g.Literal(r.rangeRingCollider)));
            g.Chain(showHover.ifFalse, g.SetActive(Static(r.highlight), g.B(false)));

            // TileClicked(tile position): build the picked tower (first parked one of that type), or deselect
            g.Row(3700f);
            var tileClicked = g.Receive("TileClicked", 1);
            var playing = g.If(tileClicked.trigger, NotOver());
            var building = g.If(playing.ifTrue, g.GreaterOrEqual(g.Get("selType"), 0));
            g.Chain(building.ifFalse,
                g.Set("selTower", g.I(-1)),
                g.SetActive(Static(r.selectionPanel), g.B(false)),
                g.SetActive(Static(r.rangeRing), g.B(false)),
                Self("Refresh"));
            g.Row(3900f);
            var clickScan = TakenScan(g.Arg(tileClicked, 0));
            g.Chain(building.ifTrue, g.Set("tileTaken", g.B(false)), clickScan);
            var affordable = g.If(clickScan.exit,
                g.And(g.Not(g.Get("tileTaken")), g.GreaterOrEqual(g.Get("gold"), Cost(g.Get("selType")))));
            var search = g.Add(new For());
            var first = Kind3I(g.Get("selType"), TD.TowerPoolStart(0), TD.TowerPoolStart(1), TD.TowerPoolStart(2));
            GraphBuilder.Value(first, search.firstIndex);
            GraphBuilder.Value(g.IAdd(first, Kind3I(g.Get("selType"), TD.TowerPool[0], TD.TowerPool[1], TD.TowerPool[2])), search.lastIndex);
            g.Chain(affordable.ifTrue, g.Set("foundTower", g.I(-1)), search);
            var parked = g.Less(g.Property(typeof(Vector3), "y", g.LocalPos(g.Child(Static(r.towers), search.currentIndex))), g.F(TD.ParkedBelow));
            var take = g.If(search.body, g.And(g.Less(g.Get("foundTower"), g.I(0)), parked));
            g.Chain(take.ifTrue, g.Set("foundTower", search.currentIndex));
            var gotTower = g.If(search.exit, g.GreaterOrEqual(g.Get("foundTower"), 0));
            g.Chain(gotTower.ifTrue,
                g.Set("gold", Sub("gold", Cost(g.Get("selType")))),
                g.Send(g.Child(Static(r.towers), g.Get("foundTower")), "Build", g.Arg(tileClicked, 0), g.Get("foundTower"), Cost(g.Get("selType"))),
                CountBuilt(g.Get("selType"), 1),
                // one tower per pick: the next one is picked from the card bar again
                g.Set("selType", g.I(-1)),
                g.SetActive(Static(r.highlight), g.B(false)),
                g.SetActive(Static(r.rangeRing), g.B(false)),
                Self("Refresh"));

            // ---------------- Selected tower: upgrade / sell ----------------
            g.Row(4200f);
            var towerClicked = g.Receive("TowerClicked", 4);
            var selectTower = g.If(towerClicked.trigger, NotOver());
            var towerIndex = g.Arg(towerClicked, 0);
            var range = g.Arg(towerClicked, 3);
            var towerKind = g.Select(g.Less(towerIndex, g.I(TD.TowerPoolStart(1))), g.I(0),
                g.Select(g.Less(towerIndex, g.I(TD.TowerPoolStart(2))), g.I(1), g.I(2)));
            g.Chain(selectTower.ifTrue,
                g.SetMany(new[]
                {
                    ("selType", g.I(-1)), ("selTower", towerIndex), ("selKind", towerKind),
                    ("selLevel", g.Arg(towerClicked, 1)), ("selSpent", g.Arg(towerClicked, 2)),
                }),
                g.SetActive(Static(r.selectionPanel), g.B(true)),
                g.SetActive(Static(r.highlight), g.B(false)),
                g.SetLocalPos(Static(r.rangeRing), RingY(g.LocalPos(g.Child(Static(r.towers), g.Get("selTower"))))),
                g.SetM(typeof(Transform), nameof(Transform.localScale), Static(r.rangeRing), g.Vec3(range, g.F(1f), range)),
                g.SetActive(Static(r.rangeRing), g.B(true)),
                g.Unselectable(g.Literal(r.rangeRingCollider)),
                Self("Refresh"));

            g.Row(4500f);
            var upgradeClick = g.If(g.OnClick(r.buttonUpgrade.gameObject).trigger,
                g.And(g.GreaterOrEqual(g.Get("selTower"), 0), g.Less(g.Get("selLevel"), g.I(3))));
            var payUpgrade = g.If(upgradeClick.ifTrue, g.GreaterOrEqual(g.Get("gold"), UpgradeCost()));
            // the tower answers with TowerClicked (new level, spent, range), which refreshes the panel
            g.Chain(payUpgrade.ifTrue,
                g.Set("gold", Sub("gold", UpgradeCost())),
                g.Send(g.Child(Static(r.towers), g.Get("selTower")), "Upgrade", UpgradeCost()));

            g.Row(4700f);
            var sellClick = g.If(g.OnClick(r.buttonSell.gameObject).trigger, g.GreaterOrEqual(g.Get("selTower"), 0));
            g.Chain(sellClick.ifTrue,
                g.Set("gold", Add("gold", g.IntDiv(g.Get("selSpent"), g.I(2)))),
                g.Send(g.Child(Static(r.towers), g.Get("selTower")), "Sell"),
                CountBuilt(g.Get("selKind"), -1),
                g.Set("selTower", g.I(-1)),
                g.SetActive(Static(r.selectionPanel), g.B(false)),
                g.SetActive(Static(r.rangeRing), g.B(false)),
                Self("Refresh"));

            g.Row(4900f);
            g.Chain(g.OnClick(r.buttonRestart.gameObject).trigger, Self("Restart"));

            // ---------------- HUD ----------------
            g.Row(5100f);
            var refresh = g.Receive("Refresh", 0);
            var steps = new List<ControlInput>();
            void Number(Material[] digits, Func<ValueOutput> value)
            {
                int place = 1;
                foreach (var material in digits)
                {
                    var unit = g.Sub(s.showDigit);
                    GraphBuilder.Value(g.Literal(material), unit.valueInputs["material"]);
                    GraphBuilder.Value(value(), unit.valueInputs["value"]);
                    GraphBuilder.Value(g.I(place), unit.valueInputs["place"]);
                    steps.Add(unit.controlInputs["enter"]);
                    place *= 10;
                }
            }
            Number(r.gold, () => g.Get("gold"));
            Number(r.lives, () => g.Get("lives"));
            Number(r.wave, () => g.Get("wave"));
            Number(r.score, () => g.Get("score"));
            Number(r.upgradeCost, () => g.Select(g.GreaterOrEqual(g.Get("selLevel"), 3), g.I(0), UpgradeCost()));
            Number(r.sell, () => g.IntDiv(g.Get("selSpent"), g.I(2)));
            for (int k = 0; k < 3; k++)
                Number(r.cardCount[k], () => g.Get("built" + k));
            for (int k = 0; k < 3; k++)
            {
                steps.Add(g.SetActive(Static(r.cardSelected[k]), g.Eq(g.Get("selType"), g.I(k))).enter);
                // greyed out when too expensive or when every tower of the pool is built
                steps.Add(g.SetActive(Static(r.cardDisabled[k]),
                    g.Or(g.Less(g.Get("gold"), g.I(TD.TowerCost[k])), g.GreaterOrEqual(g.Get("built" + k), g.I(TD.TowerPool[k])))).enter);
                steps.Add(g.SetActive(Static(r.pips[k]), g.GreaterOrEqual(g.Get("selLevel"), k + 1)).enter);
            }
            steps.Add(g.SetActive(Static(r.upgradeMax), g.GreaterOrEqual(g.Get("selLevel"), 3)).enter);
            steps.Add(g.SetActive(Static(r.upgradeDisabled),
                g.And(g.Less(g.Get("selLevel"), g.I(3)), g.Less(g.Get("gold"), UpgradeCost()))).enter);
            // build grid visible only while a card is picked: toggle the tiles only when that changes
            var wantGrid = g.GreaterOrEqual(g.Get("selType"), 0);
            var gridShown = g.Get("gridShown");
            var gridChanged = g.Add(new If());
            GraphBuilder.Value(g.And(g.Not(g.And(wantGrid, gridShown)), g.Not(g.And(g.Not(wantGrid), g.Not(gridShown)))), gridChanged.condition);
            steps.Add(gridChanged.enter);
            var showTiles = g.Loop(r.tiles.childCount);
            GraphBuilder.Flow(gridChanged.ifTrue, showTiles.enter);
            g.Chain(showTiles.body, g.SetM(typeof(Renderer), nameof(Renderer.enabled), g.Child(Static(r.tiles), showTiles.currentIndex), wantGrid));
            g.Chain(showTiles.exit, g.Set("gridShown", wantGrid));
            // tooltips of buttons that were just hidden go with them (a hidden element may never report the pointer
            // leaving); the upgrade tooltip follows the selected tower's level
            var tipFrom = g.Get("tipFrom");
            var tipGone = g.Add(new If());
            GraphBuilder.Value(g.Or(
                g.And(g.Or(g.Eq(tipFrom, g.I(TD.TipUpgrade)), g.Eq(tipFrom, g.I(TD.TipSell))), g.Less(g.Get("selTower"), g.I(0))),
                g.And(g.Eq(tipFrom, g.I(TD.TipSkip)), g.Not(g.Eq(g.Get("state"), g.I(0))))), tipGone.condition);
            steps.Add(tipGone.enter);
            g.Chain(tipGone.ifTrue, Self("HideTip", tipFrom));
            var tipUpgrade = g.Add(new If());
            GraphBuilder.Value(g.And(g.Eq(tipFrom, g.I(TD.TipUpgrade)), g.GreaterOrEqual(g.Get("selTower"), 0)), tipUpgrade.condition);
            steps.Add(tipUpgrade.enter);
            g.Chain(tipUpgrade.ifTrue, Self("ShowTip", UpgradeTip(), g.I(TD.TipUpgrade)));
            g.FanOut(refresh.trigger, steps);

            g.Row(5400f);
            var refreshCountdown = g.Receive("RefreshCountdown", 0);
            steps = new List<ControlInput>();
            Number(r.countdown, () => g.CeilToInt(g.Get("countdown")));
            g.FanOut(refreshCountdown.trigger, steps);

            // ---------------- Tooltips ----------------
            // ShowTip(tooltip index, source): one tooltip at a time, shown while its HUD element is hovered.
            // HideTip(source) only hides the tooltip that source showed: leaving one element and entering the next can
            // arrive in either order.
            g.Row(5700f);
            var showTip = g.Receive("ShowTip", 2);
            var showSeq = g.Sequence(2);
            GraphBuilder.Flow(showTip.trigger, showSeq.enter);
            var hadTip = g.If(showSeq.multiOutputs[0], g.GreaterOrEqual(g.Get("tip"), 0));
            g.Chain(hadTip.ifTrue, g.SetActive(Tooltip(g.Get("tip")), g.B(false)));
            g.Chain(showSeq.multiOutputs[1],
                g.SetMany(new[] { ("tip", g.Arg(showTip, 0)), ("tipFrom", g.Arg(showTip, 1)) }),
                g.SetActive(Tooltip(g.Arg(showTip, 0)), g.B(true)),
                // SetActive(true) makes it hoverable again: over the pointer it would end the hover that shows it
                g.Unselectable(Tooltip(g.Arg(showTip, 0))));

            g.Row(5900f);
            var hideTip = g.Receive("HideTip", 1);
            var hideNow = g.If(hideTip.trigger, g.And(g.Eq(g.Get("tipFrom"), g.Arg(hideTip, 0)), g.GreaterOrEqual(g.Get("tip"), 0)));
            g.Chain(hideNow.ifTrue,
                g.SetActive(Tooltip(g.Get("tip")), g.B(false)),
                g.SetMany(new[] { ("tip", g.I(-1)), ("tipFrom", g.I(-1)) }));

            g.Row(6100f);
            void Hover(GameObject source, int from, ValueOutput tip)
            {
                g.Chain(g.OnHover(source).trigger, Self("ShowTip", tip, g.I(from)));
                g.Chain(g.OnUnhover(source).trigger, Self("HideTip", g.I(from)));
            }
            for (int k = 0; k < TD.StatNames.Length; k++)
                Hover(r.stats[k].gameObject, TD.TipStats + k, g.I(TD.TipStats + k));
            for (int k = 0; k < 3; k++)
                Hover(r.cards[k].gameObject, TD.TipCards + k, g.I(TD.TipCards + k));
            Hover(r.buttonUpgrade.gameObject, TD.TipUpgrade, UpgradeTip());
            Hover(r.buttonSell.gameObject, TD.TipSell, g.I(TD.TipSell));
            Hover(r.buttonSkip.gameObject, TD.TipSkip, g.I(TD.TipSkip));
            return g.graph;
        }

        #endregion
    }

    /// <summary>GraphBuilder plus the helpers the shared (This-based) tower defense graphs need: a null target means
    /// the machine's own GameObject, other targets are value outputs (GetChild, scene variables, literals).</summary>
    internal class TG : GraphBuilder
    {
        private static readonly Vector2 EaseOutBackA = new Vector2(0.34f, 1.56f), EaseOutBackB = new Vector2(0.64f, 1f);

        public ValueOutput I(int value) => Literal(value);
        public ValueOutput F(float value) => Literal(value);
        public ValueOutput B(bool value) => Literal(value);

        public ValueOutput SceneVar(string name)
        {
            var unit = Add(new GetVariable { kind = VariableKind.Scene }, 0f, 120f);
            unit.name.SetDefaultValue(name);
            return unit.value;
        }

        public ValueOutput DeltaTime() => Add(new GetMember(new Member(typeof(UnityEngine.Time), nameof(UnityEngine.Time.deltaTime))), 0f, 160f).value;
        public ValueOutput Time() => Add(new GetMember(new Member(typeof(UnityEngine.Time), nameof(UnityEngine.Time.time))), 0f, 160f).value;

        public ValueOutput GetM(Type type, string member, ValueOutput target)
        {
            var unit = Add(new GetMember(new Member(type, member)), 0f, 160f);
            if (target != null) Value(target, unit.target);
            return unit.value;
        }

        public SetMember SetM(Type type, string member, ValueOutput target, ValueOutput value)
        {
            var unit = Add(new SetMember(new Member(type, member)));
            if (target != null) Value(target, unit.target);
            Value(value, unit.input);
            return unit;
        }

        public ValueOutput LocalPos(ValueOutput target) => GetM(typeof(Transform), nameof(Transform.localPosition), target);
        public SetMember SetLocalPos(ValueOutput target, ValueOutput value) => SetM(typeof(Transform), nameof(Transform.localPosition), target, value);

        public ValueOutput Child(ValueOutput parent, ValueOutput index)
        {
            var unit = Add(new InvokeMember(new Member(typeof(Transform), nameof(Transform.GetChild), new[] { typeof(int) })), 0f, 160f);
            if (parent != null) Value(parent, unit.target);
            Value(index, unit.inputParameters[0]);
            return unit.result;
        }

        public InvokeMember SetActive(ValueOutput target, ValueOutput active)
        {
            var unit = Add(new InvokeMember(new Member(typeof(GameObject), nameof(GameObject.SetActive), new[] { typeof(bool) })));
            if (target != null) Value(target, unit.target);
            Value(active, unit.inputParameters[0]);
            return unit;
        }

        /// <summary>Instance method without arguments on the machine's own component (Animation.Play, ...).</summary>
        public InvokeMember Invoke(Type type, string method) =>
            Add(new InvokeMember(new Member(type, method, Type.EmptyTypes)));

        public TriggerCustomEvent Send(ValueOutput target, string name, params ValueOutput[] args)
        {
            var unit = Trigger(name, args);
            if (target != null) Value(target, unit.target);
            return unit;
        }

        public ValueOutput Arg(CustomEvent unit, int index) => unit.argumentPorts[index];

        public If If(ControlOutput enter, ValueOutput condition)
        {
            var unit = Add(new If());
            Value(condition, unit.condition);
            Flow(enter, unit.enter);
            return unit;
        }

        /// <summary>Connects the units in series (first control input/output of each) and returns the last output.</summary>
        public new ControlOutput Chain(ControlOutput from, params IUnit[] units)
        {
            foreach (var unit in units)
            {
                Flow(from, unit.controlInputs.First());
                from = unit.controlOutputs.First();
            }
            return from;
        }

        public SetVariables SetMany(IEnumerable<(string name, ValueOutput value)> assignments) => base.SetMany(assignments.ToList());

        public ValueOutput Select(ValueOutput condition, ValueOutput ifTrue, ValueOutput ifFalse)
        {
            var unit = Add(new SelectUnit(), 0f, 60f);
            Value(condition, unit.condition);
            Value(ifTrue, unit.ifTrue);
            Value(ifFalse, unit.ifFalse);
            return unit.selection;
        }

        public ValueOutput Or(ValueOutput a, ValueOutput b)
        {
            var unit = Add(new Or(), 0f, 60f);
            Value(a, unit.a);
            Value(b, unit.b);
            return unit.result;
        }

        public ValueOutput Eq(ValueOutput a, ValueOutput b)
        {
            var unit = Add(new Equal { numeric = true }, 0f, 60f);
            Value(a, unit.a);
            Value(b, unit.b);
            return unit.comparison;
        }

        public ValueOutput GreaterOrEqual(ValueOutput a, ValueOutput b)
        {
            var unit = Add(new GreaterOrEqual(), 0f, 60f);
            Value(a, unit.a);
            Value(b, unit.b);
            return unit.comparison;
        }

        public new ValueOutput GreaterOrEqual(ValueOutput a, float b) => GreaterOrEqual(a, Literal(b));
        public ValueOutput GreaterOrEqual(ValueOutput a, int b) => GreaterOrEqual(a, Literal(b));

        public ValueOutput LessOrEqual(ValueOutput a, ValueOutput b)
        {
            var unit = Add(new LessOrEqual(), 0f, 60f);
            Value(a, unit.a);
            Value(b, unit.b);
            return unit.comparison;
        }

        public ValueOutput Max(ValueOutput a, ValueOutput b) => Mathf2(nameof(Mathf.Max), a, b);
        public ValueOutput Min(ValueOutput a, ValueOutput b) => Mathf2(nameof(Mathf.Min), a, b);
        public ValueOutput CeilToInt(ValueOutput v) => Call(typeof(Mathf), nameof(Mathf.CeilToInt), new[] { typeof(float) }, v);

        public ValueOutput IAdd(ValueOutput a, ValueOutput b) => GenericAdd(a, b);
        public ValueOutput IAdd(ValueOutput a, int b) => GenericAdd(a, Literal(b));

        public ValueOutput ISub(ValueOutput a, ValueOutput b)
        {
            var unit = Add(new GenericSubtract(), 0f, 60f);
            Value(a, unit.minuend);
            Value(b, unit.subtrahend);
            return unit.difference;
        }

        /// <summary>min(a, cap) for ints.</summary>
        public ValueOutput IMin(ValueOutput a, int cap) => Select(Greater(a, Literal(cap)), Literal(cap), a);

        public ValueOutput Vec3Sub(ValueOutput a, ValueOutput b)
        {
            var unit = Add(new Vector3Subtract(), 0f, 60f);
            Value(a, unit.minuend);
            Value(b, unit.subtrahend);
            return unit.difference;
        }

        public ValueOutput SqrDistance(ValueOutput a, ValueOutput b) =>
            Property(typeof(Vector3), nameof(Vector3.sqrMagnitude), Vec3Sub(a, b));

        public ValueOutput Look(ValueOutput direction) =>
            Call(typeof(Quaternion), nameof(Quaternion.LookRotation), new[] { typeof(Vector3) }, direction);

        public InterpolateMember InterpolateSelf(string member, Vector3 value, float duration, bool overshoot)
        {
            var unit = Add(new InterpolateMember(new Member(typeof(Transform), member)));
            // all inputs connected (InterpolateMember re-applies its own defaults when the graph is deserialized)
            Value(Literal(value), unit.input);
            Value(Literal(duration), unit.duration);
            Value(Literal(overshoot ? EaseOutBackA : new Vector2(0.42f, 0f)), unit.pointA);
            Value(Literal(overshoot ? EaseOutBackB : new Vector2(0.58f, 1f)), unit.pointB);
            return unit;
        }

        public OnPointerClick OnClickSelf() => Add(new OnPointerClick());

        /// <summary>Pointer enters / leaves <paramref name="target"/> or its children (event/onHoverIn / onHoverOut).</summary>
        public OnPointerEnter OnHover(GameObject target)
        {
            var unit = Add(new OnPointerEnter());
            unit.target.SetDefaultValue(target);
            return unit;
        }

        public OnPointerExit OnUnhover(GameObject target)
        {
            var unit = Add(new OnPointerExit());
            unit.target.SetDefaultValue(target);
            return unit;
        }

        // ---- subgraph ports ----

        public GraphInput SubInput(params (string key, Type type)[] values)
        {
            graph.controlInputDefinitions.Add(new ControlInputDefinition { key = "enter" });
            foreach (var (key, type) in values)
                graph.valueInputDefinitions.Add(new ValueInputDefinition { key = key, type = type });
            return Add(new GraphInput());
        }

        public GraphOutput SubOutput(params (string key, Type type)[] values)
        {
            graph.controlOutputDefinitions.Add(new ControlOutputDefinition { key = "exit" });
            foreach (var (key, type) in values)
                graph.valueOutputDefinitions.Add(new ValueOutputDefinition { key = key, type = type });
            return Add(new GraphOutput());
        }

        public SubgraphUnit Sub(ScriptGraphAsset asset) => Add(new SubgraphUnit(asset));

        /// <summary>Instance method without arguments on a given component (Animation.Play on another object ...).</summary>
        public InvokeMember InvokeOn(Component target, string method)
        {
            var unit = Add(new InvokeMember(new Member(target.GetType(), method, Type.EmptyTypes)));
            Value(Literal(target), unit.target);
            return unit;
        }

        /// <summary>Collider.enabled = false: exported as KHR_node_selectability selectable = false (also for the
        /// node's children). Needed after SetActive(true), which makes a node selectable again.</summary>
        public SetMember Unselectable(ValueOutput target) => SetM(typeof(Collider), nameof(Collider.enabled), target, B(false));

        /// <summary>A member of Camera.main (activeCamera pointers in glTF). Camera.main has to be connected directly
        /// to the member's target for the exporter to detect it.</summary>
        public ValueOutput MainCamera(Type type, string member)
        {
            var main = Add(new GetMember(new Member(typeof(Camera), nameof(Camera.main))), 0f, 160f).value;
            return GetM(type, member, main);
        }
    }
}
#endif
