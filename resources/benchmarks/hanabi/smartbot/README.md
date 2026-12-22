# Two-player SmartBot bridge

The following files are unmodified Git blobs from [Quuxplusone/Hanabi](https://github.com/Quuxplusone/Hanabi), redistributed with the upstream [MIT license](LICENSE).

| File | Git blob |
| --- | --- |
| SmartBot.cc | `96d0d35b3f5ce3b2082a2900e3f36e56b30567bd` |
| SmartBot.h | `8b0002ba6dcd572d2e3441ac87e74b75d6948612` |
| LICENSE | `2bb9114701f447d14020bb29c77ee78c11dd1ccd` |

The local `Hanabi.h` and `seat.cc` implement the API subset needed by SmartBot. The [Python bridge](../../../../src/socialrsi/adapters/benchmarks/hanabi/smartbot.py) normalizes the evaluated seat to 0, maps HLE ranks 0–4 to values 1–5, and maps HLE colors R,Y,G,W,B to ordinal indices 0–4. The bot receives public clue masks and revealed cards after the corresponding action. The HLE simulator enforces legality and scores the game.

Build from the repository root with CMake 3.16+ and a C++17 compiler.

```powershell
cmake -S resources/benchmarks/hanabi/smartbot -B .cache/socialrsi_smartbot -DCMAKE_BUILD_TYPE=Release
cmake --build .cache/socialrsi_smartbot --config Release
```

Use the [benchmark instructions](../../../../docs/benchmarks_5tom/BASELINES.md) to run the resulting executable as a focal player. Each episode has its own process. This bridge targets the two-player HLE rules, so comparisons with other SmartBot implementations should state the simulator and conventions.
