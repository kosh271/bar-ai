# Vein validation

The native tests use the locally installed Recoil 2026.09.03 and Beyond All Reason test-32096-66fbac2. Each pair uses the same map, factions and start positions, with the candidate moved to the opposite side for the second game. The seed is 120903. A run ends at game over or 25 game minutes. The observer reads game state without issuing orders. The runner records the engine, package and loaded game and map checksums. BARb Hard runs set `cheating=0`.

## Automated checks

- 71 Rust tests pass. Formatting, Clippy with warnings denied, and private-item Rustdoc with warnings denied pass.
- 74 Python tests and 22 subtests pass across the duel runner, headless matches, installation, and the native build and runtime checks.
- The offline release build produced a Windows x64 DLL and the six-file Survey package.

## Native checks

The packaged DLL has SHA-256 `96371dee41c6d31ea2c04de8a6ef541e93306911cd7588d30f56ff0f9fb5e32c`. It recorded **13 wins, 0 losses and 3 time limits** against the original Vein. Against BARb Hard it recorded **0 wins, 4 losses and 2 time limits**. The original Vein recorded 0 wins, 6 losses and 0 time limits against BARb Hard on the same map and side pairings.

The results within each cell are for the candidate on team 0 and team 1, in that order.

| Scenario | Against original Vein | Against BARb Hard |
| --- | --- | --- |
| TitanDuel, standard starts | win / win | loss / loss |
| Houses of Tripolis | time limit / win | — |
| TitanDuel, close land starts | win / win | — |
| Crater Islands, underwater starts | time limit / win | — |
| Crater Islands, air starts | win / time limit | — |
| All That Glitters | win / win | time limit / loss |
| Comet Catcher | win / win | time limit / loss |
| TitanDuel, Legion and Cortex | win / win | — |

The native trace also shows an organic air transition on Houses of Tripolis after the T2 bot lab and all three opening extractor upgrades completed. That game reached the time limit. Vein held 150 completed extractors and the opposing commander remained alive. The unresolved naval start also ended with both commanders alive.

Raw manifests and results are under `target/series/simple-policy-120903`, `target/series/simple-policy-barb-120903` and `target/series/control-120903`.

### Controlled model checks

| Condition | Observed behavior |
| --- | --- |
| Close TitanDuel start with default defense weights | The candidate completed three defenses. |
| Same scenario with a high defense-worth threshold | Zero candidate defense orders and zero completed defenses. |
| Completed starting T2 factory and two completed T2 opening extractors | Air program started at frame 7860, recorded a score of 0.80 and began aircraft production. |
| The same accelerated build chain with a strongly negative air bias | The candidate still completed the extractor upgrades. It issued zero air factory orders. |
| Two completed advanced extractors and no starting T2 factory | Zero air factory orders. |

The air controls grant structures and reduce selected costs to exercise the gates in a short window. Match strength is measured only by the side-swapped duels.

## Reproduce

Run from the MikeBench root with the packages and maps in place. The output directories must be new.

```powershell
pwsh -File ai/Vein/package.ps1
$data = 'C:/Program Files/Beyond-All-Reason/data'
$checkpoint = 'ai/Vein/target/checkpoints/96e741a0efb6a4eeb4f5757f935518a842f973a230f635fbf2eb692d798ec932'
python -m ai.Vein.duel $data ai/Vein/target/series/retest water close islands titan tripolis glitters comet legion --seed 120903 --baseline $checkpoint --jobs 2
python -m ai.Vein.duel $data ai/Vein/target/series/retest-barb titan glitters comet --seed 120903 --jobs 2
```

A time limit leaves the winner unresolved. These games cover one seed, eight scenarios and three factions. The headless results measure the native simulation. They leave human play, multiplayer team behavior and performance on other game versions unmeasured.
