//! gto-solver: a JSON-lines front end to b-inary/postflop-solver for the GTO trainer.
//!
//! Reads one JSON request per line on stdin and writes JSON lines on stdout. Every response
//! line carries the request's `id`. A `solve` request also emits `{"event":"progress",...}`
//! lines before its final result. Commands:
//!
//! - `tree`   {config}                      -> the abstract action tree (no cards needed)
//! - `memory` {spec}                        -> estimated bytes, plain and compressed
//! - `solve`  {spec, out, max_iters, target_pct, compress} -> solves and saves to `out`
//! - `query`  {path, history}               -> node info, per-hand strategy, EV and equity
//!
//! `history` is a list of action indices as in `PostFlopGame::play` (a card id at chance
//! nodes). Cards are 0..51 = rank * 4 + suit, suits c, d, h, s (same as the Python engine).
//!
//! Copyright (C) 2026 the GTO Trainer contributors. AGPL-3.0-or-later.

use std::collections::VecDeque;
use std::io::{self, BufRead, Write};
use std::time::Instant;

use postflop_solver::*;
use serde::Deserialize;
use serde_json::{json, Value};

#[derive(Deserialize, Clone)]
struct TreeCfg {
    starting_pot: i32,
    effective_stack: i32,
    #[serde(default)]
    rake_rate: f64,
    #[serde(default)]
    rake_cap: f64,
    flop_bet: String,
    flop_raise: String,
    turn_bet: String,
    turn_raise: String,
    river_bet: String,
    river_raise: String,
    #[serde(default)]
    add_allin_threshold: f64,
    #[serde(default)]
    force_allin_threshold: f64,
    #[serde(default)]
    merging_threshold: f64,
    /// "flop" (default), "turn" or "river": where the tree starts.
    #[serde(default)]
    initial_state: Option<String>,
}

#[derive(Deserialize)]
struct Spec {
    oop_range: String,
    ip_range: String,
    /// Board cards dealt so far, e.g. "Td9d6h" or "Td9d6h Qc".
    board: String,
    tree: TreeCfg,
}

fn bet_sizes(bet: &str, raise: &str) -> Result<BetSizeOptions, String> {
    BetSizeOptions::try_from((bet, raise)).map_err(|e| format!("bet sizes {bet:?}/{raise:?}: {e}"))
}

fn tree_config(c: &TreeCfg) -> Result<TreeConfig, String> {
    let flop = bet_sizes(&c.flop_bet, &c.flop_raise)?;
    let turn = bet_sizes(&c.turn_bet, &c.turn_raise)?;
    let river = bet_sizes(&c.river_bet, &c.river_raise)?;
    let initial_state = match c.initial_state.as_deref().unwrap_or("flop") {
        "flop" => BoardState::Flop,
        "turn" => BoardState::Turn,
        "river" => BoardState::River,
        s => return Err(format!("bad initial_state {s:?}")),
    };
    Ok(TreeConfig {
        initial_state,
        starting_pot: c.starting_pot,
        effective_stack: c.effective_stack,
        rake_rate: c.rake_rate,
        rake_cap: c.rake_cap,
        flop_bet_sizes: [flop.clone(), flop],
        turn_bet_sizes: [turn.clone(), turn],
        river_bet_sizes: [river.clone(), river],
        turn_donk_sizes: None,
        river_donk_sizes: None,
        add_allin_threshold: c.add_allin_threshold,
        force_allin_threshold: c.force_allin_threshold,
        merging_threshold: c.merging_threshold,
    })
}

fn parse_board(s: &str) -> Result<Vec<Card>, String> {
    let compact: String = s.chars().filter(|c| !c.is_whitespace()).collect();
    if compact.len() % 2 != 0 {
        return Err(format!("bad board {s:?}"));
    }
    (0..compact.len() / 2).map(|i| card_from_str(&compact[2 * i..2 * i + 2])).collect()
}

fn build_game(spec: &Spec) -> Result<PostFlopGame, String> {
    let board = parse_board(&spec.board)?;
    if !(3..=5).contains(&board.len()) {
        return Err("board must have 3 to 5 cards".into());
    }
    let mut cfg = spec.tree.clone();
    cfg.initial_state = Some(["flop", "turn", "river"][board.len() - 3].to_string());
    let card_config = CardConfig {
        range: [
            spec.oop_range.parse().map_err(|e| format!("oop range: {e}"))?,
            spec.ip_range.parse().map_err(|e| format!("ip range: {e}"))?,
        ],
        flop: [board[0], board[1], board[2]],
        turn: *board.get(3).unwrap_or(&NOT_DEALT),
        river: *board.get(4).unwrap_or(&NOT_DEALT),
    };
    let tree = ActionTree::new(tree_config(&cfg)?)?;
    PostFlopGame::with_config(card_config, tree)
}

fn action_json(a: &Action) -> Value {
    match *a {
        Action::None => json!({"kind": "none"}),
        Action::Fold => json!({"kind": "fold"}),
        Action::Check => json!({"kind": "check"}),
        Action::Call => json!({"kind": "call"}),
        Action::Bet(x) => json!({"kind": "bet", "amount": x}),
        Action::Raise(x) => json!({"kind": "raise", "amount": x}),
        Action::AllIn(x) => json!({"kind": "allin", "amount": x}),
        Action::Chance(c) => json!({"kind": "chance", "card": c}),
    }
}

/// Depth-first dump of the abstract tree, using upstream's navigation semantics:
/// chance nodes are skipped by `available_actions`/`play`, and an all-in runout counts as
/// terminal. A chance node is reported with the decision node after it as its child.
fn dump_tree(tree: &mut ActionTree, player: u8) -> Value {
    if tree.is_terminal_node() {
        return json!({"node": "terminal"});
    }
    if tree.is_chance_node() {
        return json!({"node": "chance", "child": dump_decision(tree, 0)});
    }
    dump_decision(tree, player)
}

fn dump_decision(tree: &mut ActionTree, player: u8) -> Value {
    let actions = tree.available_actions().to_vec();
    let mut children = Vec::with_capacity(actions.len());
    for a in &actions {
        tree.play(*a).unwrap();
        children.push(dump_tree(tree, player ^ 1));
        tree.undo().unwrap();
    }
    json!({
        "node": "player",
        "player": player,
        "actions": actions.iter().map(action_json).collect::<Vec<_>>(),
        "children": children,
    })
}

struct Loaded {
    path: String,
    game: PostFlopGame,
}

struct Server {
    cache: VecDeque<Loaded>,
    cache_size: usize,
}

fn emit(out: &mut impl Write, v: &Value) {
    let _ = writeln!(out, "{v}");
    let _ = out.flush();
}

impl Server {
    fn game(&mut self, path: &str) -> Result<&mut PostFlopGame, String> {
        if let Some(i) = self.cache.iter().position(|l| l.path == path) {
            let l = self.cache.remove(i).unwrap();
            self.cache.push_front(l);
        } else {
            let (game, _memo): (PostFlopGame, String) = load_data_from_file(path, None)?;
            if self.cache.len() >= self.cache_size {
                self.cache.pop_back();
            }
            self.cache.push_front(Loaded { path: path.to_string(), game });
        }
        Ok(&mut self.cache[0].game)
    }

    fn handle(&mut self, req: &Value, out: &mut impl Write) -> Result<Value, String> {
        let cmd = req["cmd"].as_str().ok_or("missing cmd")?;
        match cmd {
            "ping" => Ok(json!({"pong": true})),
            "tree" => {
                let cfg: TreeCfg =
                    serde_json::from_value(req["config"].clone()).map_err(|e| e.to_string())?;
                let mut tree = ActionTree::new(tree_config(&cfg)?)?;
                Ok(json!({"tree": dump_tree(&mut tree, 0)}))
            }
            "memory" => {
                let spec: Spec =
                    serde_json::from_value(req["spec"].clone()).map_err(|e| e.to_string())?;
                let game = build_game(&spec)?;
                let (plain, compressed) = game.memory_usage();
                Ok(json!({"bytes": plain, "bytes_compressed": compressed}))
            }
            "solve" => {
                let spec: Spec =
                    serde_json::from_value(req["spec"].clone()).map_err(|e| e.to_string())?;
                let path = req["out"].as_str().ok_or("missing out")?;
                let max_iters = req["max_iters"].as_u64().unwrap_or(1000) as u32;
                let target_pct = req["target_pct"].as_f64().unwrap_or(0.5);
                let compress = req["compress"].as_bool().unwrap_or(true);
                let every = req["progress_every"].as_u64().unwrap_or(10).max(1) as u32;
                let mut game = build_game(&spec)?;
                let (plain, compressed) = game.memory_usage();
                game.allocate_memory(compress);
                let pot = spec.tree.starting_pot as f32;
                let target = pot * target_pct as f32 / 100.0;
                let start = Instant::now();
                let mut expl = f32::INFINITY;
                let mut iters = 0;
                for i in 0..max_iters {
                    solve_step(&game, i);
                    iters = i + 1;
                    if iters % every == 0 || iters == max_iters {
                        expl = compute_exploitability(&game);
                        emit(
                            out,
                            &json!({"id": req["id"], "event": "progress", "iter": iters,
                                    "exploitability_pct": 100.0 * expl / pot,
                                    "seconds": start.elapsed().as_secs_f64()}),
                        );
                        if expl <= target {
                            break;
                        }
                    }
                }
                finalize(&mut game);
                let level = if compress { Some(3) } else { None };
                save_data_to_file(&game, "gto-trainer", path, level)?;
                Ok(json!({
                    "iters": iters,
                    "exploitability_pct": 100.0 * expl / pot,
                    "seconds": start.elapsed().as_secs_f64(),
                    "bytes": if compress { compressed } else { plain },
                    "path": path,
                }))
            }
            "query" => {
                let path = req["path"].as_str().ok_or("missing path")?;
                let history: Vec<usize> = serde_json::from_value(req["history"].clone())
                    .map_err(|e| format!("history: {e}"))?;
                let game = self.game(path)?;
                game.back_to_root();
                game.apply_history(&history);
                let board = game.current_board();
                if game.is_terminal_node() {
                    return Ok(json!({"node": "terminal", "board": board}));
                }
                if game.is_chance_node() {
                    let mask = game.possible_cards();
                    let cards: Vec<u8> = (0..52u8).filter(|c| mask & (1u64 << c) != 0).collect();
                    return Ok(json!({"node": "chance", "board": board, "possible_cards": cards}));
                }
                game.cache_normalized_weights();
                let p = game.current_player();
                let hands: Vec<[u8; 2]> =
                    game.private_cards(p).iter().map(|&(a, b)| [a, b]).collect();
                let o = p ^ 1;
                let opp_hands: Vec<[u8; 2]> =
                    game.private_cards(o).iter().map(|&(a, b)| [a, b]).collect();
                Ok(json!({
                    "node": "player",
                    "player": p,
                    "board": board,
                    "pot_amounts": game.total_bet_amount(),
                    "actions": game.available_actions().iter().map(action_json).collect::<Vec<_>>(),
                    "hands": hands,
                    "weights": game.normalized_weights(p),
                    "strategy": game.strategy(),
                    "ev": game.expected_values(p),
                    "ev_detail": game.expected_values_detail(p),
                    "equity": game.equity(p),
                    "opp_hands": opp_hands,
                    "opp_weights": game.normalized_weights(o),
                    "opp_equity": game.equity(o),
                }))
            }
            _ => Err(format!("unknown cmd {cmd:?}")),
        }
    }
}

fn main() {
    let stdin = io::stdin();
    let stdout = io::stdout();
    let mut out = stdout.lock();
    let mut server = Server { cache: VecDeque::new(), cache_size: 2 };
    for line in stdin.lock().lines() {
        let Ok(line) = line else { break };
        if line.trim().is_empty() {
            continue;
        }
        let req: Value = match serde_json::from_str(&line) {
            Ok(v) => v,
            Err(e) => {
                emit(&mut out, &json!({"ok": false, "error": format!("bad json: {e}")}));
                continue;
            }
        };
        let resp = match server.handle(&req, &mut out) {
            Ok(mut v) => {
                v["ok"] = json!(true);
                v["id"] = req["id"].clone();
                v
            }
            Err(e) => json!({"id": req["id"], "ok": false, "error": e}),
        };
        emit(&mut out, &resp);
    }
}
