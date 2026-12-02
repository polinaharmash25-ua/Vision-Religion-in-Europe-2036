# religion_nl.py — believing / belonging / practising, Нідерланди (EVS/WVS, ZA7505)
# Що робить: (1) таблиця за когортами і хвилями, (2) прогноз до 2036 з діапазоном, (3) самотест.
# Залежності: pip install pandas numpy statsmodels matplotlib pyreadstat

import zipfile
import tempfile
from pathlib import Path
import tkinter as tk
from tkinter import filedialog

import numpy as np
import pandas as pd
import pyreadstat
import statsmodels.api as sm
import statsmodels.formula.api as smf
import matplotlib.pyplot as plt


def select_zip_file() -> str:
    """Відкриває діалог вибору ZIP-файлу (аналог file.choose() у R)."""
    root = tk.Tk()
    root.withdraw()
    path = filedialog.askopenfilename(
        title="Оберіть архів EVS/WVS (ZA7505 .zip)",
        filetypes=[("ZIP archives", "*.zip"), ("All files", "*.*")],
    )
    root.destroy()
    if not path:
        raise FileNotFoundError("Шлях до ZIP-файлу не обрано.")
    return path


def weighted_mean(x: pd.Series, w: pd.Series) -> float:
    mask = x.notna() & w.notna()
    if not mask.any():
        return np.nan
    return float(np.average(x[mask], weights=w[mask]))


def pct(x: pd.Series, w: pd.Series) -> float:
    return 100.0 * weighted_mean(x, w)


# ---- 0. Дані ---------------------------------------------------------------
def load_data(zip_path: str) -> pd.DataFrame:
    with tempfile.TemporaryDirectory() as tmpdir:
        with zipfile.ZipFile(zip_path, "r") as zf:
            sav_members = [m for m in zf.namelist() if m.lower().endswith(".sav")]
            target_member = sav_members[0] if sav_members else zf.namelist()[0]
            sav_path = zf.extract(target_member, path=tmpdir)

        cols = ["cntry", "year", "gwght", "F025", "F028", "F034", "X002"]
        df, _ = pyreadstat.read_sav(sav_path, usecols=cols)

    df = df[df["cntry"] == 528].copy()  # 528 = Нідерланди

    for col in ["F025", "F028", "F034", "X002"]:
        df[col] = df[col].where(df[col] >= 0, np.nan)  # від'ємні коди = пропуски

    df["w"] = df["gwght"]
    df["year"] = df["year"].astype(int)
    df["by"] = df["X002"]

    df["belonging"] = np.where(df["F025"].notna(), (df["F025"] > 0).astype(float), np.nan)
    df["believing"] = np.where(df["F034"].notna(), (df["F034"] == 1).astype(float), np.nan)
    df["practising"] = np.where(df["F028"].notna(), (df["F028"] <= 3).astype(float), np.nan)

    cohort_labels = ["≤1945", "1946–60", "1961–75", "1976–90", "1991+"]
    df["cohort"] = pd.cut(
        df["by"],
        bins=[0, 1945, 1960, 1975, 1990, 3000],
        labels=cohort_labels,
        right=True,
    )
    return df


# ---- 1. Рівні за когортами і хвилями (%) -----------------------------------
def compute_cohort_table(d: pd.DataFrame, dims: list[str]) -> pd.DataFrame:
    cohort_order = ["≤1945", "1946–60", "1961–75", "1976–90", "1991+", "Усі"]
    rows = []

    for v in dims:
        sub = d[d["cohort"].notna()]
        for (yr, coh), grp in sub.groupby(["year", "cohort"], observed=True):
            rows.append({
                "dimension": v,
                "cohort": str(coh),
                "year": int(yr),
                "pct": pct(grp[v], grp["w"]),
                "n": int(grp[v].notna().sum()),
            })

        for yr, grp in d.groupby("year"):
            rows.append({
                "dimension": v,
                "cohort": "Усі",
                "year": int(yr),
                "pct": pct(grp[v], grp["w"]),
                "n": int(grp[v].notna().sum()),
            })

    tab = pd.DataFrame(rows)
    tab["cohort"] = pd.Categorical(tab["cohort"], categories=cohort_order, ordered=True)
    tab["dimension"] = pd.Categorical(tab["dimension"], categories=dims, ordered=True)
    tab = tab.sort_values(["dimension", "cohort", "year"]).reset_index(drop=True)
    return tab


def plot_cohorts(tab: pd.DataFrame, dims: list[str]) -> None:
    sub = tab[tab["cohort"] != "Усі"].copy()
    fig, axes = plt.subplots(1, len(dims), figsize=(14, 4.5), sharey=False)

    for ax, dim in zip(axes, dims):
        df_dim = sub[sub["dimension"] == dim]
        for yr, grp in df_dim.groupby("year"):
            ax.plot(grp["cohort"].astype(str), grp["pct"], marker="o", label=str(yr))
        ax.set_title(dim)
        ax.set_xlabel("Когорта народження")
        ax.tick_params(axis="x", rotation=30)
        ax.grid(True, linestyle="--", alpha=0.4)

    axes[0].set_ylabel("% дорослих")
    axes[-1].legend(title="Рік")
    plt.tight_layout()
    plt.show()


# ---- 2. Прогноз: когортне заміщення + зсув усередині когорт -----------------
BM = 0.11
AM = 0.010 * np.exp(-BM * 65)  # наближена смертність (Гомперц)
MIDS = np.array([1936.0, 1953.0, 1968.0, 1983.0])
COHORT_LEVELS = ["≤1945", "1946–60", "1961–75", "1976–90", "1991+"]


def surv(age: np.ndarray, h: float) -> np.ndarray:
    return np.exp(-AM / BM * (np.exp(BM * (age + h)) - np.exp(BM * age)))


def expit(x: np.ndarray) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-x))


def project(
    dat: pd.DataFrame,
    v: str,
    target: int,
    lam: float = 0.0,
    mult: float = 0.0,
    flat: bool = True,
) -> float:
    base = int(dat["year"].max())
    two = dat["year"].nunique() > 1  # остання хвиля навчання

    m = dat[dat[v].notna() & dat["cohort"].notna()].copy()
    m["y"] = m[v].astype(float)
    m["period"] = (m["year"] - base) / 5.0
    m["cohort_str"] = pd.Categorical(m["cohort"].astype(str), categories=COHORT_LEVELS, ordered=False)

    formula = "y ~ C(cohort_str) - 1 + period" if two else "y ~ C(cohort_str) - 1"
    model = smf.glm(
        formula=formula,
        data=m,
        family=sm.families.Binomial(),
        freq_weights=m["w"],
    )
    fit = model.fit()

    lv = np.array([fit.params[f"C(cohort_str)[{c}]"] for c in COHORT_LEVELS], dtype=float)
    beta = float(fit.params["period"]) if two else 0.0

    b = dat[(dat["year"] == base) & (dat["cohort"].notna())].copy()
    bmax = float(b["by"].max())
    mid5 = (1991.0 + bmax) / 2.0
    md = np.append(MIDS, mid5)
    h = float(target - base)

    raw_sizes = np.array([b.loc[b["cohort"] == k, "w"].sum() for k in COHORT_LEVELS], dtype=float)
    size = raw_sizes * surv(base - md, h)

    per_year = b.loc[(b["by"] >= bmax - 12) & (b["by"] <= bmax), "w"].sum() / 13.0
    n_new = max(target - 18.0 - bmax, 0.0)
    new_mid = (bmax + 1.0 + target - 18.0) / 2.0

    # Когортний нахил (лише спадний) для когорт 3..5 (індекси 2, 3, 4)
    slope_fit = np.polyfit(md[2:5], lv[2:5], deg=1)
    s = min(float(slope_fit[0]), 0.0)

    lv_new = lv[4] + (0.0 if flat else mult * s * (new_mid - mid5))
    drift = lam * min(beta, 0.0) * h / 5.0

    p = expit(np.append(lv, lv_new) + drift)
    pop = np.append(size, per_year * n_new)
    return float(np.sum(pop * p) / np.sum(pop))


SCENARIOS = {
    "A": {"lam": 0.0, "mult": 0.0, "flat": True},   # стабілізація
    "B": {"lam": 0.5, "mult": 1.0, "flat": False},  # базовий (половина спаду)
    "C": {"lam": 1.0, "mult": 2.0, "flat": False},  # прискорена секуляризація (повний спад)
}


def run_forecast(
    dat: pd.DataFrame,
    v: str,
    target: int,
    n_boot: int = 200,
    rng: np.random.Generator | None = None,
) -> pd.DataFrame:
    if rng is None:
        rng = np.random.default_rng(1)

    est = {
        name: project(dat, v, target, cfg["lam"], cfg["mult"], cfg["flat"])
        for name, cfg in SCENARIOS.items()
    }

    sims = {name: [] for name in SCENARIOS}
    grouped_years = [grp for _, grp in dat.groupby("year")]

    for _ in range(n_boot):
        boot_parts = [
            grp.iloc[rng.integers(0, len(grp), size=len(grp))]
            for grp in grouped_years
        ]
        bs = pd.concat(boot_parts, ignore_index=True)
        for name, cfg in SCENARIOS.items():
            sims[name].append(project(bs, v, target, cfg["lam"], cfg["mult"], cfg["flat"]))

    rows = []
    for name in SCENARIOS:
        arr = np.asarray(sims[name], dtype=float)
        rows.append({
            "dimension": v,
            "scenario": name,
            "estimate": 100.0 * est[name],
            "lo": 100.0 * float(np.quantile(arr, 0.025)),
            "hi": 100.0 * float(np.quantile(arr, 0.975)),
        })
    return pd.DataFrame(rows)


def plot_forecast(tab: pd.DataFrame, fc: pd.DataFrame, dims: list[str]) -> None:
    obs = tab[tab["cohort"] == "Усі"].copy()
    fig, axes = plt.subplots(1, len(dims), figsize=(14, 4.5), sharey=False)
    offsets = {"A": -0.8, "B": 0.0, "C": 0.8}

    for ax, dim in zip(axes, dims):
        obs_dim = obs[obs["dimension"] == dim]
        ax.plot(obs_dim["year"], obs_dim["pct"], marker="o", color="black", label="Факт")

        fc_dim = fc[fc["dimension"] == dim]
        for _, row in fc_dim.iterrows():
            scen = row["scenario"]
            x_pos = 2036 + offsets[scen]
            y_val = row["estimate"]
            yerr = [[y_val - row["lo"]], [row["hi"] - y_val]]
            ax.errorbar(x_pos, y_val, yerr=yerr, fmt="o", capsize=4, label=f"Сценарій {scen}")

        ax.set_title(dim)
        ax.grid(True, linestyle="--", alpha=0.4)

    axes[0].set_ylabel("% дорослих")
    axes[-1].legend(title="Показник / Сценарій")
    fig.suptitle("Прогноз до 2036: сценарії A–C з 95% бутстреп-інтервалами")
    plt.tight_layout()
    plt.show()


# ---- 3. Самотест: навчаємось на 2017, «прогнозуємо» 2022 і порівнюємо з фактом
def run_backtest(d: pd.DataFrame, dims: list[str], rng: np.random.Generator) -> pd.DataFrame:
    d17 = d[d["year"] == 2017].copy()
    d22 = d[d["year"] == 2022].copy()

    rows = []
    for v in dims:
        r = run_forecast(d17, v, target=2022, n_boot=100, rng=rng)
        lo = float(r["lo"].min())
        hi = float(r["hi"].max())
        act = pct(d22[v], d22["w"])
        naive = pct(d17[v], d17["w"])
        sys_est = float(r.loc[r["scenario"] == "B", "estimate"].iloc[0])

        rows.append({
            "dimension": v,
            "naive_2017": naive,
            "system": sys_est,
            "range_lo": lo,
            "range_hi": hi,
            "actual_2022": act,
            "err_system": sys_est - act,
            "err_naive": naive - act,
            "inside_range": bool(lo <= act <= hi),
        })
    return pd.DataFrame(rows)


def main() -> None:
    rng = np.random.default_rng(1)
    dims = ["believing", "belonging", "practising"]

    zip_path = select_zip_file()
    d = load_data(zip_path)

    # 1. Таблиця та графік за когортами
    tab = compute_cohort_table(d, dims)
    tab_print = tab.copy()
    tab_print["pct"] = tab_print["pct"].round(1)
    print("
--- 1. Рівні за когортами і хвилями (%) ---")
    print(tab_print.to_string(index=False))
    plot_cohorts(tab, dims)

    # 2. Прогноз до 2036
    fc = pd.concat([run_forecast(d, v, target=2036, n_boot=200, rng=rng) for v in dims], ignore_index=True)

    rng_summary = (
        fc.groupby("dimension", as_index=False)
        .apply(
            lambda g: pd.Series({
                "base_2036": round(float(g.loc[g["scenario"] == "B", "estimate"].iloc[0]), 1),
                "range_lo": round(float(g["lo"].min()), 1),
                "range_hi": round(float(g["hi"].max()), 1),
            }),
            include_groups=False,
        )
    )

    fc_print = fc.copy()
    for col in ["estimate", "lo", "hi"]:
        fc_print[col] = fc_print[col].round(1)

    print("
--- 2. Прогноз до 2036 за сценаріями ---")
    print(fc_print.to_string(index=False))
    print("
--- Підсумковий діапазон A–C ---")
    print(rng_summary.to_string(index=False))
    plot_forecast(tab, fc, dims)

    # 3. Самотест (2017 -> 2022)
    test = run_backtest(d, dims, rng=rng)
    test_print = test.copy()
    num_cols = test_print.select_dtypes(include=[np.number]).columns
    test_print[num_cols] = test_print[num_cols].round(1)

    print("
--- 3. Самотест (навчання 2017 -> прогноз 2022) ---")
    print(test_print.to_string(index=False))


if __name__ == "__main__":
    main()
