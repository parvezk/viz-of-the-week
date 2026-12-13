On claude-opus-5-5, resuming from the log took about 5 s (median) against about 13 s for restarting from scratch, and cost about half as much. Caching made no real difference to wall time but cut cost by about 70% for both runs.

| caching | run | trials | median `wall_s` | median `cost_usd` |
|---|---|---|---|---|
| off | `restart_from_scratch` | 5 | 12.727 | 0.050108 |
| off | `resume_from_log` | 5 | 5.028 | 0.024172 |
| on | `restart_from_scratch` | 5 | 13.057 | 0.014254 |
| on | `resume_from_log` | 5 | 4.892 | 0.007223 |

The medians are computed from `experiment.csv`. `wall_s` is observed (timed by the parent process); `cost_usd` is computed in the source as tokens × list price, so it is not a billed amount.

- **Wall time:** restarting took 2.5 times as long as resuming with caching off and 2.7 times with caching on (computed).
- **Cost:** restarting cost 2.1 times as much as resuming with caching off and 2.0 times with caching on (computed).
- **Caching:** turning it on moved median wall time by 3% or less either way, and cut median cost by 72% for restart and 70% for resume (computed).

Caveats:
- **Small sample:** each group has 5 trials of one task on one day (2026-11-12), and I ran no significance test.
- **One slow trial:** trial 4 was much slower in three groups (restart 29.262 s and 29.149 s; resume with caching off 10.611 s). The file does not say why. The medians are barely affected; means would be.
- **Recovery process only:** the killed original run is a separate row and is not included in either number.
- **Fixed kill point:** every run was killed after step 6 of 10, so a restart repeats 6 of 10 model calls. The size of the gap depends on that choice.

I changed nothing in the data: the 20 rows used have no duplicates or nulls in the two columns, and every process finished with the correct answer. The files were at `/mnt/session/uploads/mnt/data/`, not `/mnt/data/`. The reference report's computed numbers concern the WildClaw trace tables, which were not supplied, so I could not check them.

The chart is a horizontal grouped bar chart with D3 inlined, so it opens offline; it repeats the table underneath.

Files are in `/mnt/session/outputs/`:
- `median_wall_s_grouped_bar.html`
- `median_wall_cost_by_run_caching.csv`
- `notes.md`