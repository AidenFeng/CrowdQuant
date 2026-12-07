# Feature library

Implementation: `crowdquant/features.py`. A feature receives a `FeatureContext` and may use only: the current snapshot; strictly earlier snapshots of the same event tier; cutoff evidence with `observed_at <= as_of`; registry metadata; external observations with `available_at <= as_of`. Missing inputs return `None`; nothing is imputed as zero. Report `coverage()` alongside any model.

`compute()` and `build_panel()` use `default_features()`, which excludes features that read unversioned registry fields (`time_to_doors_hours`, `competing_events_same_night`); requesting them needs `allow_unversioned=True` and is exploratory only (validation finding A-3). Panels refuse synthetic external or cutoff inputs for non-synthetic snapshots. Known limitation: rows are ordered by `available_at`, so a delayed observation can be older than its own history (finding A-8, open).

| Feature | Family | Definition | Point-in-time rule | Hypotheses |
|---|---|---|---|---|
| `time_to_cutoff_hours` | time | Hours to the effective trading cutoff minus buffer (default 15 min) | `CutoffRegistry.effective_cutoff(as_of)` | H011, H001, H012 |
| `log_time_to_cutoff` | time | log(1 + max(0, above)) | as above | H011 |
| `cutoff_uncertain` | time | 1 if censored or conflicting evidence | as above | H011 |
| `time_to_doors_hours` | time | Hours to scheduled doors | registry (scheduled time). Excluded by default until event fields are versioned (#9) | H011, H001 |
| `imbalance_l1` | imbalance | (bid qty - ask qty)/(total) at best level | snapshot | H002, H015 |
| `imbalance_l3` | imbalance | Same over three levels | snapshot | H002, H003 |
| `spread_relative` | liquidity | Spread / mid, two-sided uncrossed only | snapshot | H003, H008 |
| `depth_bid_l3`, `depth_ask_l3` | liquidity | Displayed quantity, three levels | snapshot; `None` if any quantity hidden | H003, H008 |
| `book_two_sided` | liquidity | 1 two-sided, 0 otherwise, `None` if unknown | snapshot | H008, H012 |
| `ask_depth_change_1h` | liquidity | Relative change in ask depth vs >= 1 h earlier (net change, not trades) | history | H008, H012 |
| `ask_momentum_1h` | momentum | Relative change in best ask vs >= 1 h earlier | history | H012, H015 |
| `mid_momentum_3h` | momentum | Relative change in mid vs >= 3 h earlier | history | H012 |
| `ask_to_face` | momentum | Best ask / face value | registry | H001, H006 |
| `dj_popularity_max` | popularity | Max `popularity_index` across billed DJs | latest reading with `available_at <= as_of` | H004, H009 |
| `precip_probability` | weather | Precipitation probability for the event night | latest forecast vintage, never realized weather | H013 |
| `temperature_forecast_c` | weather | Temperature forecast for doors | latest forecast vintage | H013 |
| `competing_events_same_night` | competition | Other events, same city, doors within 4 h, announced by as_of | `None` if any candidate lacks `announced_at`. Excluded by default until status and doors are versioned (#9) | H007, H013 |

## Adding a feature

Decorate a function with `@feature(name, family, description, hypotheses)`. Add a test that the value is `None` when inputs are missing. The panel-wide no-lookahead test (`tests/test_features.py::test_no_lookahead`) must keep passing.

## Not yet available

DJ popularity, weather and competing-event inputs have no authorized source yet. Candidate sources need their own permission and terms review before collection. Event registry fields (doors, status) are not versioned; a revision history is required before `time_to_doors_hours` can be used empirically.
