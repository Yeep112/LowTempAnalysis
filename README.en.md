# Low-Temperature Analysis

**[繁體中文](README.md)**

Open a QCoDeS `.db` file and click through to Ic, Fraunhofer, MAR, T_c, Hall, dual-gate, TLM and FET results. No scripting needed.
Built for **low-temperature transport**: superconducting junctions, 2D materials, gated devices. Free and open source (MIT).

> **The interface is in Traditional Chinese only for now.** Axis labels and units on the plots are mostly symbols; some legends and notes are in Chinese.
> If an English interface would make you use it, please open an issue and say so.

![Main window: plot type on the left, runs in the middle, figure on the right](docs/images/ui.png)

![Six example analyses, all on synthetic data](docs/images/analyses.png)

## Try it in three minutes

1. **Code → Download ZIP**, then unzip to a permanent folder.
2. Double-click **`install.bat`** (Windows). You need Python with numpy, scipy and matplotlib; Anaconda has all of them.
3. Start the program and press **「▷ 沒有資料？用範例資料試試看」** ("No data? Try the sample data"). It opens 34 synthetic runs covering every kind of analysis.

On macOS or Linux, run `python -m lta app` in the folder. The test suite runs on Windows and macOS.

QCoDeS itself is not required. Your original data is **never modified**, and everything works offline.

## What it does

| Area | Analyses |
|---|---|
| Superconducting junctions | Ic vs B with Fraunhofer fit (ΔB, B₀, effective area), current density J(x) (Dynes–Fulton), Ic vs T fits, excess current, Ic·R_N, MAR with BCS gap fit |
| Superconducting films | T_c (10/50/90 %), transition width, RRR, warm-up/cool-down hysteresis |
| Gated 2D devices | dual-gate maps in n and D, charge-neutrality line, Landau fan with filling factors, Hall density and mobility |
| Devices | TLM contact resistance, FET transfer curves (Vth, SS, on/off, mobility) |
| General | IV, dV/dI, d²V/dI², lock-in, colour maps with linecuts, FFT, background removal, run-to-run subtraction |

Fits report value ± error, number of points and R², and warn when a number should not be trusted.
Every release has to pass checks against synthetic data with known answers ([list, in Chinese](docs/驗證案例.md)).

## When something else is a better choice

- Building your own processing pipeline from nodes, or fast live plotting: [plottr](https://github.com/toolsforexperiments/plottr)
- Browsing very large QCoDeS databases in a browser: [arbok-inspector](https://pypi.org/project/arbok-inspector/)
- Fitting arbitrary models with lmfit, many filters: [InSpectra Gadget (qcodes++)](https://qcodespp.github.io/offline_plotting.html)

## Known limits

- Reads QCoDeS SQLite `.db` files only.
- Channels are recognised automatically by name and unit (current in A, voltage in V, field in T, gate names containing BG or TG). If your file uses other names, the program tells you, and **Tools → 🔌 指定通道** (assign channels) lets you say what each column is. This has only been tried on our own and synthetic data, so please open an issue if something is read incorrectly.
- Maintained mainly by one person.

## Licence

MIT. See [LICENSE](LICENSE).
