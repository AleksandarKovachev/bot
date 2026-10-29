"""Strategy finder: search many configurations in the background, then read the report."""

import json
import os
import secrets
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import streamlit as st

from po3bt import jobs, presets
from po3bt.data import sync as data_sync
from po3bt.data import sync_trades
from po3bt.search import view
from po3bt.search.report import NO_ELIGIBLE, count_reveals, default_reveals_path, reveal_holdout
from po3bt.search.spec import PROFILES, REGIMES, FinderError, FinderSpec, holdout_start
from po3bt.settings import FILLS, MODES, SIGNALS
from po3bt.sim.backtest import run_backtest
from po3bt.stats.metrics import summary
from po3bt.ui_model import (
    ASSETS,
    DURATIONS,
    MODE_LABELS,
    SIGNAL_LABELS,
    describe_settings,
    job_fraction,
    job_line,
    ordered_jobs,
    summary_tiles,
    utc_midnight,
)

FINDER_FILLS = tuple(fill for fill in FILLS if fill != "last_quote")
FILL_CHOICES = {"next_quote": "Next quote", "trades": "Real trades"}
DEFAULT_RANGE_DAYS = 28
CPUS = os.cpu_count() or 2
DEFAULT_WORKERS = max(1, CPUS - 1)
CONFIRM_TEXT = "I understand the holdout is used up after this"
SAVE_LOCKED = (
    "Saving is locked until the holdout is revealed — a preset has no date range, so it could "
    "run on the holdout."
)
NEW_ACTIONS = "Actions"


def build_spec(values: dict) -> FinderSpec:
    return FinderSpec(
        asset=values["asset"],
        duration=values["duration"],
        start_ts=utc_midnight(values["start_date"]),
        end_ts=utc_midnight(values["end_date"]),
        regime=values["regime"],
        holdout_frac=values["holdout_pct"] / 100,
        families=tuple(values["families"]),
        modes=tuple(values["modes"]),
        budget=int(values["budget"]),
        fill=values["fill"],
        premium=float(values["premium"]),
        latency_s=int(values["latency_s"]),
        seed=int(values["seed"]),
        min_bets_per_fold=int(values["min_bets_per_fold"]),
        profile=values["profile"],
    )


def input_controls() -> dict:
    today = datetime.now(timezone.utc).date()
    values = {}
    left, middle, right = st.columns(3)
    with left:
        values["asset"] = st.selectbox("Asset", ASSETS, format_func=str.upper, key="f_asset")
        values["duration"] = st.selectbox("Duration", DURATIONS, key="f_duration")
        values["regime"] = st.selectbox("Regime", REGIMES, key="f_regime", help=view.REGIME_HELP)
        regime_slot = st.empty()
    with middle:
        values["start_date"] = st.date_input(
            "Start date (UTC)", value=today - timedelta(days=DEFAULT_RANGE_DAYS), key="f_start"
        )
        values["end_date"] = st.date_input("End date (UTC, exclusive)", value=today, key="f_end")
        values["holdout_pct"] = st.slider(
            "Holdout (%)", min_value=10, max_value=50, value=20, step=5, key="f_holdout"
        )
    with right:
        values["families"] = st.multiselect(
            "Families", SIGNALS, default=list(SIGNALS), format_func=SIGNAL_LABELS.get,
            key="f_families",
        )  # fmt: skip
        values["modes"] = st.multiselect(
            "Modes", MODES, default=["after_close"], format_func=MODE_LABELS.get, key="f_modes"
        )
        values["profile"] = st.selectbox(
            "Profile", PROFILES, index=PROFILES.index("balanced"), key="f_profile"
        )
    first, second, third, fourth, fifth, sixth, seventh = st.columns(7)
    values["budget"] = first.number_input(
        "Budget (configurations)", min_value=1, value=300, step=50, key="f_budget"
    )
    values["fill"] = second.selectbox(
        "Fill", FINDER_FILLS, format_func=FILL_CHOICES.get, key="f_fill"
    )
    values["premium"] = third.number_input(
        "Premium", min_value=0.0, max_value=0.2, value=0.01, step=0.01, format="%.2f",
        key="f_premium",
    )  # fmt: skip
    values["latency_s"] = fourth.number_input(
        "Latency (s)", min_value=0, value=2, step=1, key="f_latency"
    )
    values["seed"] = fifth.number_input("Seed", min_value=0, value=0, step=1, key="f_seed")
    values["min_bets_per_fold"] = sixth.number_input(
        "Min bets per fold", min_value=1, value=20, step=5, key="f_min_bets"
    )
    values["workers"] = seventh.number_input(
        "Workers", min_value=1, max_value=CPUS, value=DEFAULT_WORKERS, step=1, key="f_workers",
        help="Processes that backtest at once. Each holds a configuration's candles and series "
        "(GBs on long 1m ranges): lower it when memory is short.",
    )  # fmt: skip
    try:
        regime_slot.caption(view.effective_start_note(build_spec(values)))
    except ValueError:  # a spec Start cannot run (no range, family or mode): it is disabled
        pass
    return values


def discard_run(run_dir: Path) -> None:
    (run_dir / "spec.json").unlink(missing_ok=True)
    run_dir.rmdir()


FINDER_WHILE_SYNC = (
    "A sync of this market is running. Start the search when it is done: the search must "
    "not read data that is changing."
)


def start_finder(values: dict, runs_root: Path, cache_dir: Path) -> None:
    try:
        spec = build_spec(values)
    except ValueError as error:
        st.error(str(error))
        return
    jobs_dir = jobs.default_jobs_dir()
    all_jobs = jobs.list_jobs(jobs_dir) if jobs_dir.exists() else []
    syncs = {jobs.market_lock(kind, spec.asset, spec.duration) for kind in ("sync", "trades")}
    if jobs.running_holder(all_jobs, syncs):
        st.warning(FINDER_WHILE_SYNC)
        return
    job_stamp = f"{datetime.now(timezone.utc):%Y%m%d-%H%M%S}-{secrets.token_hex(3)}"
    run_dir = runs_root / "search" / job_stamp
    run_dir.mkdir(parents=True, exist_ok=True)
    spec_path = run_dir / "spec.json"
    spec_path.write_text(spec.to_json(), encoding="utf-8")
    argv = [
        "-m", "po3bt.search",
        "--spec", str(spec_path),
        "--run-dir", str(run_dir),
        "--cache-dir", str(cache_dir),
        "--workers", str(int(values["workers"])),
    ]  # fmt: skip
    try:
        jobs.start_job(
            "finder", argv, jobs_dir, lock=jobs.market_lock("finder", spec.asset, spec.duration)
        )
    except jobs.JobBusy:
        discard_run(run_dir)
        st.warning("A finder run of this market is already running.")
        return
    except (OSError, ValueError) as error:
        discard_run(run_dir)
        st.error(f"Could not start the search: {error}")
        return
    st.session_state["f_run"] = run_dir.name
    st.info("Search started in the background. Follow it under Jobs in the sidebar.")


@st.fragment(run_every=2)
def jobs_panel() -> None:
    jobs_dir = jobs.default_jobs_dir()
    all_jobs = jobs.list_jobs(jobs_dir) if jobs_dir.exists() else []
    if not all_jobs:
        st.caption("No jobs yet.")
    for job in ordered_jobs(all_jobs):
        st.caption(job_line(job))
        if job.state == jobs.RUNNING:
            st.progress(job_fraction(job))
            if st.button("Stop", key=f"stop_{job.id}"):
                jobs.stop_job(job, jobs_dir)


def job_of_run(run_dir: Path) -> jobs.JobState | None:
    jobs_dir = jobs.default_jobs_dir()
    if not jobs_dir.exists():
        return None
    for job in jobs.list_jobs(jobs_dir):
        if job.kind == "finder" and str(run_dir) in job.argv:
            return job
    return None


@st.fragment(run_every=2)
def run_progress(run_dir: Path) -> None:
    if (run_dir / "report.json").exists():
        st.rerun()
    job = job_of_run(run_dir)
    if job is None:
        st.info("This run has no report and no job.")
        return
    st.caption(job_line(job))
    if job.state == jobs.RUNNING:
        st.progress(job_fraction(job))
    elif job.state != jobs.DONE:
        st.error(job.error or f"The search {job.state} before it wrote a report.")


def show_leaderboard(report: dict, run_dir: Path) -> dict | None:
    """The leaderboard with single-row selection; the selected row, else the recommendation."""
    frame = view.leaderboard_frame(report)
    if frame.empty:
        st.info(NO_ELIGIBLE[0].upper() + NO_ELIGIBLE[1:] + ".")
        return view.recommendation_row(report)
    event = st.dataframe(
        frame,
        hide_index=True,
        on_select="rerun",
        selection_mode="single-row",
        column_order=list(view.LEADERBOARD_COLUMNS),
        column_config={
            "Win rate": st.column_config.NumberColumn(format="%.1f%%"),
            "Break-even": st.column_config.NumberColumn(format="%.1f%%"),
            "Edge (pp)": st.column_config.NumberColumn(format="%.2f"),
            "PnL": st.column_config.NumberColumn(format="$%.2f"),
            "ROI": st.column_config.NumberColumn(format="%.1f%%"),
            "p (boot)": st.column_config.NumberColumn(format="%.3f"),
            "p (Holm)": st.column_config.NumberColumn(format="%.3f"),
            "Edge +1¢ (pp)": st.column_config.NumberColumn(format="%.2f"),
            "Eligible": st.column_config.CheckboxColumn(
                help="Enough bets over all the folds to be recommended (min bets per fold × "
                "folds, twice that under conservative)."
            ),
            "Recommended": st.column_config.CheckboxColumn(help="The finder's recommendation."),
        },
        key=f"f_leaderboard_{run_dir.name}",
    )
    return view.selected_row(report, list(event.selection.rows) if event is not None else [])


def show_tiles(title: str, tiles: list[tuple[str, str]]) -> None:
    st.subheader(title)
    for slot, (label, value) in zip(st.columns(len(tiles) or 1), tiles):
        slot.metric(f"{title} {label}", value)


def show_walk_forward(report: dict) -> None:
    show_tiles("Walk-forward", view.summary_tiles_of(report["walk_forward"]["summary"]))
    stability = report["walk_forward"].get("stability")
    if stability is not None:
        st.caption(f"Pick stability: {stability * 100:.0f}% of folds picked the recommendation.")
    if report["walk_forward"]["equity"]:
        st.plotly_chart(view.walk_forward_figure(report), width="stretch")
    st.subheader("Picks")
    st.dataframe(view.picks_frame(report), hide_index=True)


def show_actions(report: dict, row: dict | None, run_dir: Path) -> None:
    st.subheader(NEW_ACTIONS)
    if row is None:
        st.caption("No strategy to act on.")
        return
    s = view.handover_settings(report, row)
    st.caption(f"Acting on: {describe_settings(s)}")
    if report.get("holdout") is None:
        st.caption("The holdout stays locked until it is revealed: the range ends before it.")
    if st.button("Open in backtester", key="f_open"):
        st.session_state["pending_settings"] = json.loads(s.canonical_json())
        # the Backtest page warns that this range is the search's own data
        st.session_state["pending_origin"] = view.finder_origin(report, run_dir.name)
        st.switch_page("backtest_page.py")
    locked = report.get("holdout") is None
    with st.expander("Save as preset…"):
        if locked:
            st.caption(SAVE_LOCKED)
        name = st.text_input("Preset name", key="f_preset_name")
        description = st.text_area("Description", key="f_preset_description")
        if st.button("Save", key="f_save_preset", disabled=locked):
            save_preset(name.strip(), description.strip(), s)


def save_preset(name: str, description: str, s) -> None:
    if not name:
        st.error("Name the preset first.")
        return
    try:
        presets.save_preset(
            presets.default_dir(), presets.preset_from_settings(name, description, "finder", s)
        )
    except (ValueError, OSError) as error:
        st.error(f"Could not save {name!r}: {error}")
        return
    st.success(f"Saved preset {name!r}.")


def show_holdout(run_dir: Path, report: dict) -> None:
    st.subheader("Holdout")
    spec = FinderSpec.from_json(json.dumps(report["spec"]))
    count = count_reveals(
        default_reveals_path(), spec.asset, spec.duration, spec.start_ts, spec.end_ts
    )
    st.caption(view.reveal_note(count))
    unclean = view.unclean_note(count)
    if unclean:
        st.warning(unclean)
    if report.get("holdout") is not None:
        show_tiles("Holdout", view.summary_tiles_of(report["holdout"]))
        return
    confirmed = st.checkbox(CONFIRM_TEXT, key="f_confirm_reveal")
    if st.button("Reveal holdout", key="f_reveal", disabled=not confirmed):
        try:
            reveal_holdout(run_dir, Path(report["bets_dir"]), default_reveals_path())
        except (FinderError, OSError, KeyError) as error:
            st.error(f"Could not reveal the holdout: {error}")
            return
        st.rerun()


def start_trades_sync(report: dict, cache_dir: Path) -> None:
    slugs = view.recommended_slugs(report, holdout=False)
    if report.get("holdout") is not None:
        slugs = sorted({*slugs, *view.recommended_slugs(report, holdout=True)})
    spec = report["spec"]
    try:
        sync_trades.launch_job(
            spec["asset"], spec["duration"], slugs, cache_dir, jobs.default_jobs_dir()
        )
    except jobs.JobBusy:
        st.warning("A trades sync of this market is already running.")
        return
    st.info("Trades sync started in the background. Follow it under Jobs in the sidebar.")


def rerun_with_real_trades(report: dict, row: dict, cache_dir: Path, run_dir: Path) -> None:
    s = replace(view.handover_settings(report, row), fill="trades")
    try:
        with st.spinner("Running the backtest with real trades..."):
            result = run_backtest(s, cache_dir)
    except (ValueError, OSError) as error:
        st.error(f"Could not run the backtest with real trades: {error}")
        return
    edge = holdout_start(FinderSpec.from_json(json.dumps(report["spec"])))
    bets = result.bets
    parts = {"Pre-holdout": summary(bets[bets["start_ts"] < edge])}
    if report.get("holdout") is not None:  # the holdout stays hidden until it is revealed
        parts["Holdout"] = summary(bets[bets["start_ts"] >= edge])
    st.session_state[f"f_trades_rerun_{run_dir.name}"] = {
        "description": row["description"],
        "no_trades": result.counts.get("no_trades", 0),
        "tiles": {title: summary_tiles(stats) for title, stats in parts.items()},
    }


def show_verify(report: dict, row: dict | None, cache_dir: Path, run_dir: Path) -> None:
    st.subheader("Verify with real trades")
    recommendation = view.recommendation_row(report)
    if row is None or recommendation is None:
        st.caption("Nothing to verify.")
        return
    st.caption(
        "Downloads the real trades of the recommendation's bets "
        "(the holdout's too, once revealed), then runs it again priced by them."
    )
    if st.button("Verify with real trades", key="f_verify"):
        start_trades_sync(report, cache_dir)
    if st.button("Re-run with real trades", key="f_rerun_trades"):
        rerun_with_real_trades(report, recommendation, cache_dir, run_dir)
    shown = st.session_state.get(f"f_trades_rerun_{run_dir.name}")
    if shown is not None:
        st.caption(f"Real trades: {shown['description']}")
        st.caption(f"{shown['no_trades']} windows had no synced trades (skipped).")
        for title, tiles in shown["tiles"].items():
            show_tiles(f"{title} (real trades)", tiles)


def show_report_link(run_dir: Path) -> None:
    path = run_dir / "report.md"
    if not path.exists():
        return
    st.caption(f"Report: {path}")
    st.download_button(
        "Download report",
        path.read_bytes(),
        file_name=f"finder-{run_dir.name}.md",
        mime="text/markdown",
        on_click="ignore",
    )


def show_report(run_dir: Path, cache_dir: Path) -> None:
    report = json.loads((run_dir / "report.json").read_text(encoding="utf-8"))
    level, text = view.verdict_banner(report["verdict"])
    getattr(st, level)(text)
    note = view.holdout_note(report)
    if note:
        st.caption(note)
    st.caption(f"Profile: {report.get('profile', 'balanced')}")
    show_report_link(run_dir)
    show_walk_forward(report)
    st.subheader("Leaderboard")
    row = show_leaderboard(report, run_dir)
    show_actions(report, row, run_dir)
    if report.get("recommendation") is not None:
        show_holdout(run_dir, report)
        show_verify(report, row, cache_dir, run_dir)
    st.subheader("Baselines")
    baselines = view.baselines_frame(report)
    if baselines.empty:
        st.caption("No baselines.")
    else:
        st.dataframe(baselines, hide_index=True)


st.title("Strategy finder")
cache_dir = data_sync.default_cache_dir()
runs_root = view.default_runs_root()
with st.sidebar:
    st.header("Jobs")
    jobs_panel()
    st.caption(f"Cache: {cache_dir.resolve()}")

with st.expander("New search", expanded=not view.list_runs(runs_root)):
    values = input_controls()
    start_clicked = st.button(
        "Start", key="f_start_button", type="primary",
        disabled=values["end_date"] <= values["start_date"] or not values["families"]
        or not values["modes"],
    )  # fmt: skip
if start_clicked:
    start_finder(values, runs_root, cache_dir)

found = view.list_runs(runs_root)
if not found:
    st.info("No finder runs yet. Set the range above and press Start.")
else:
    names = [run.name for run in found]
    if st.session_state.get("f_run") not in names:
        st.session_state["f_run"] = names[0]
    chosen = st.selectbox("Run", names, key="f_run")
    run_path = runs_root / "search" / chosen
    if (run_path / "report.json").exists():
        show_report(run_path, cache_dir)
    else:
        run_progress(run_path)
