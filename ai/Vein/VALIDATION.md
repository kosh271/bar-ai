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

## Squad mission perceptron

The tested Windows package uses DLL SHA-256 `9d3689a803f8ede75937818637dbff8ec64a4364769b75e17c99ce43e53cda0d` and mission weights SHA-256 `502e1535253949b9d12a342b61d067fa4001dea3d55875e47f7f57544a186e46`. The control package is the previous local build, `5a72fc58735f26c8bb248b0cbab0fa06831a5b6bc86a1e36fe9cb316ada2d27b`. The matches used Recoil 2026.09.03 and BAR test-32096-66fbac2 with a 25-minute simulation limit. BARb Hard had cheating disabled. Each map uses both sides.

| Series | Wins | Losses | Time limits | Results under `target/series/` |
| --- | ---: | ---: | ---: | --- |
| Final vs. BARb Hard, TitanDuel, Glitters, Comet Catcher and Tripolis, seed 120903 | 0 | 6 | 2 | `mission-final-120903` |
| Final vs. BARb Hard, TitanDuel, seed 120904 | 0 | 2 | 0 | `mission-final-120904` |
| Exact-package repeat vs. BARb Hard, TitanDuel and Glitters, seed 120903 | 0 | 2 | 2 | `mission-final-repeat-120903` |
| Final vs. previous Vein, TitanDuel and Glitters, seed 120903 | 0 | 2 | 2 | `mission-final-v-previous-120903` |

The previous package lost all ten BARb Hard matchups matched to the first two rows. The baseline runs are `diagnose-titan-20261216-120903`, `diagnose-titan-20261216-120904` and `mission-control-120903`. With the final package, BARb Hard won every TitanDuel game. Both direct comparisons on TitanDuel went to the previous Vein. Glitters side 0 changed from a loss to a time limit on the exact-package repeat with the same seed and start script. The results show that the new allocator changes squad behavior. The samples leave an overall strength improvement unverified.

At minute ten, the largest cluster of squads assigned to offensive objectives within 650 world units fell from 3/3 and 5/5 to 1/6 and 3/5 on the original TitanDuel seed, and from 4/5 and 5/6 to 1/3 and 1/5 on the second seed. The denominators include all active squads. These counts use assigned goals in the traces and measure commitment, independent of whether squads reached their destinations.

The initial model reached three time limits in six games. The revised planner allowed observed raid targets and scout probes to compete from the start. With that planner and a common DLL, the coverage-focused weights reached three time limits in six games, and the balanced weights reached two in the same six. The more aggressive weights reached one in four on TitanDuel and Comet Catcher. Full tuning results are in `mission-first-120903`, `mission-balanced-120903`, `mission-balanced-120904`, `mission-press-120903` and `mission-coverage-120903`. The final package uses the coverage-focused weights. Each series manifest records the engine, package, and individual weight file hashes.

The release package builds offline, and 79 Rust tests and 66 Python tests passed. Rust formatting, strict Clippy and strict Rustdoc passed.

## Lanes, forecast, postures, high ground, hysteresis and tech-up

The tested Windows package uses DLL SHA-256 `c73cfc13e1e21e4f924f5fa2bf53e747660f1e2b9d2369cf3481d4c80460af21` and tech weights SHA-256 `59c7518074156c61e9560a4bb74bd1b73532f35f17db90854f52eaeff31906f7`. The control is the build from the sources as they stood before this work, DLL SHA-256 `78b8d5bac2da75c4becd202c89cc4100f75ab61a659ca60aafb8d9bda80765a4`. All runs use TitanDuel and Houses of Tripolis with both sides, seed 120901, Recoil 2026.09.03, BAR test-32096-66fbac2 and a 25-minute limit. BARb Hard had cheating disabled.

| Series | Wins | Losses | Time limits | Results under `target/series/` |
| --- | ---: | ---: | ---: | --- |
| New vs. control | 0 | 0 | 4 | `release-v-previous` |
| New vs. BARb Hard | 0 | 4 | 0 | `release-v-barb` |
| Control vs. BARb Hard | 0 | 4 | 0 | `release-old-v-barb` |

No strength improvement is shown. Against BARb Hard the new build lost at minutes 17.7 to 20.7 and the control at minutes 15.8 to 21.4. In matched pairs, two games lasted longer and two ended sooner.

Times below are game minutes for the new build.

| Series and game | T2 approved | T2 plant complete | Completed extractor upgrades |
| --- | ---: | ---: | ---: |
| vs. control, TitanDuel side 0 | 14.2 | 16.4 | 6 |
| vs. control, TitanDuel side 1 | 13.1 | 16.5 | 3 |
| vs. control, Tripolis side 0 | 8.1 | 10.9 | 12 |
| vs. control, Tripolis side 1 | 8.6 | 10.7 | 10 |
| vs. BARb, TitanDuel side 0 | 13.3 | never, lost at 17.9 | 0 |
| vs. BARb, TitanDuel side 1 | 14.5 | never, lost at 19.1 | 0 |
| vs. BARb, Tripolis side 0 | 9.8 | 12.8 | 4 |
| vs. BARb, Tripolis side 1 | 8.9 | 14.2 | 1 |

An earlier build waited for a metal bank before ordering the plant, which held one order back from minute 13.4 to minute 16. Its BARb series (`tuned-v-barb`) had 3 losses and 1 time limit, with losses at minutes 19.3 to 21.5. The final build orders without the bank and lost sooner in that sample. Four games cannot separate the effect of this gate from run-to-run variation.

No final-series log reported a factory without a lane out of the base or a squad without a terrain route. The runs do not measure decision-tick cost.

119 Rust tests and the 6 duel runner tests pass. Rust formatting, strict Clippy and strict private-item Rustdoc pass. The repository Python suite ran 352 tests with 19 skipped and 1 error, `test_storage_and_paged_history_use_the_same_run_artifacts` in the Studio server.
