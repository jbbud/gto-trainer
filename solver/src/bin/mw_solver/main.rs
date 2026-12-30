//! gto-mw-solver: multiway (2-4 player) postflop solver for the GTO trainer, JSON lines on
//! stdin/stdout like gto-solver. Every response carries the request's `id`. Commands:
//!
//! - `eval`  {hands: [[7 cards]]}                         -> {values}
//! - `solve` {tree, board, ranges, iters, buckets, seed, floor, out, progress_every}
//!           streams {"event":"progress"} lines, then {elapsed, bytes}
//! - `query` {path, history, turn, river}                 -> average strategy per hand at the node
//! - `ev`    {path, history, turn, river, samples}        -> EV per hand and action at the node
//! - `resolve` {path, history, turn, river, iters}         -> like `ev` for a river node, from
//!           an exact re-solve of the river (reach at the river from the blueprint)
//!
//! `history` lists action indices at decision nodes from the root (chance nodes are passed
//! through; their cards are `turn` / `river`). Cards are 0..51 = rank * 4 + suit. `ranges` are
//! 1326 weights per player in (a, b), a < b, a-major order. See solver.rs for the method.
//!
//! Copyright (C) 2026 the GTO Trainer contributors. AGPL-3.0-or-later.

mod eval;
mod solver;
mod tree;

use std::fs::File;
use std::io::{self, BufRead, BufReader, BufWriter, Read, Write};
use std::time::Instant;

use serde_json::{json, Value};

use solver::{Rng, Runout, Spot, Store};
use tree::{Node, RawTree, Tree};

const MAGIC: &[u8] = b"GTOMW1\n";

fn spot_from(req: &Value) -> Result<Spot, String> {
    let raw: RawTree = serde_json::from_value(req["tree"].clone()).map_err(|e| e.to_string())?;
    let tree = Tree::from_raw(raw)?;
    let board: Vec<u8> = serde_json::from_value(req["board"].clone()).map_err(|e| e.to_string())?;
    if board.len() != 3 || board.iter().any(|&c| c > 51) {
        return Err("board must be 3 cards".into());
    }
    let ranges: Vec<Vec<f64>> =
        serde_json::from_value(req["ranges"].clone()).map_err(|e| e.to_string())?;
    let buckets = req["buckets"].as_u64().unwrap_or(200) as usize;
    Spot::new(tree, [board[0], board[1], board[2]], &ranges, buckets)
}

fn solve(req: &Value, out: &mut impl FnMut(Value)) -> Result<Value, String> {
    let t0 = Instant::now();
    let spot = spot_from(req)?;
    let iters = req["iters"].as_u64().unwrap_or(10_000);
    // linear CFR by default: in tests against postflop-solver it beat CFR+ (regret floor)
    let floor = req["floor"].as_bool().unwrap_or(false);
    let every = req["progress_every"].as_u64().unwrap_or(1000).max(1);
    let mut rng = Rng(req["seed"].as_u64().unwrap_or(1));
    let mut stores = solver::make_stores(&spot);
    let bytes: usize =
        stores.iter().flatten().map(|s| 8 * s.regret.len()).sum::<usize>();
    for t in 1..=iters {
        let (turn, river) = solver::deal(&spot, &mut rng);
        let ro = Runout::new(&spot, turn, river);
        solver::iterate(&spot, &mut stores, &ro, t, floor);
        if t % every == 0 {
            out(json!({"event": "progress", "iter": t, "of": iters,
                       "elapsed": t0.elapsed().as_secs_f64()}));
        }
    }
    let path = req["out"].as_str().ok_or("missing out")?;
    let header = json!({
        "tree": req["tree"], "board": req["board"], "ranges": req["ranges"],
        "buckets": spot.buckets, "iters": iters, "seed": req["seed"],
    });
    save(path, &header, &stores).map_err(|e| format!("save {path}: {e}"))?;
    Ok(json!({"elapsed": t0.elapsed().as_secs_f64(), "bytes": bytes,
              "nodes": spot.tree.nodes.len(), "decisions": stores.iter().flatten().count()}))
}

fn save(path: &str, header: &Value, stores: &[Option<Store>]) -> io::Result<()> {
    let mut f = BufWriter::new(File::create(path)?);
    let h = serde_json::to_vec(header)?;
    f.write_all(MAGIC)?;
    f.write_all(&(h.len() as u64).to_le_bytes())?;
    f.write_all(&h)?;
    for st in stores.iter().flatten() {
        for x in &st.avg {
            f.write_all(&x.to_le_bytes())?;
        }
    }
    f.flush()
}

fn load(path: &str) -> Result<(Spot, Vec<Option<Store>>), String> {
    let mut f = BufReader::new(File::open(path).map_err(|e| format!("{path}: {e}"))?);
    let mut magic = vec![0u8; MAGIC.len()];
    f.read_exact(&mut magic).map_err(|e| e.to_string())?;
    if magic != MAGIC {
        return Err(format!("{path}: not a multiway solution"));
    }
    let mut len = [0u8; 8];
    f.read_exact(&mut len).map_err(|e| e.to_string())?;
    let mut h = vec![0u8; u64::from_le_bytes(len) as usize];
    f.read_exact(&mut h).map_err(|e| e.to_string())?;
    let header: Value = serde_json::from_slice(&h).map_err(|e| e.to_string())?;
    let spot = spot_from(&header)?;
    let mut stores = solver::make_stores(&spot);
    let mut buf = [0u8; 4];
    for st in stores.iter_mut().flatten() {
        for x in st.avg.iter_mut() {
            f.read_exact(&mut buf).map_err(|e| e.to_string())?;
            *x = f32::from_le_bytes(buf);
        }
    }
    Ok((spot, stores))
}

/// Walks `history` from the root. Returns the decision node reached and every player's reach
/// along the way under the average strategies (for the given runout).
fn walk(
    spot: &Spot,
    stores: &[Option<Store>],
    ro: &Runout,
    history: &[usize],
) -> Result<(usize, Vec<Vec<f32>>), String> {
    let mut reach = solver::reach0(spot, ro);
    let mut idx = 0;
    let mut h = history.iter();
    loop {
        match &spot.tree.nodes[idx] {
            Node::Chance { child } => idx = *child,
            Node::Decision { player, children, .. } => {
                let Some(&k) = h.next() else { return Ok((idx, reach)) };
                if k >= children.len() {
                    return Err(format!("action {k} out of range at node {idx}"));
                }
                let st = stores[idx].as_ref().unwrap();
                let sigma = solver::strategy(st, spot, ro, true);
                for i in 0..spot.n(*player) {
                    reach[*player][i] *= sigma[i * st.acts + k];
                }
                idx = children[k];
            }
            _ => return Err("history ends at a terminal".into()),
        }
    }
}

fn cards_opt(req: &Value, key: &str) -> Option<u8> {
    req[key].as_u64().map(|c| c as u8)
}

/// Runouts to average over for a node: the given cards, completed by sampling.
fn runouts(spot: &Spot, req: &Value, k: usize) -> Vec<Runout> {
    let turn = cards_opt(req, "turn");
    let river = cards_opt(req, "river");
    let mut rng = Rng(req["seed"].as_u64().unwrap_or(7));
    let mut out = Vec::new();
    let reps = if river.is_some() { 1 } else { k.max(1) };
    for _ in 0..reps {
        let (mut t, mut r) = solver::deal(spot, &mut rng);
        if let Some(c) = turn {
            t = c;
            while r == t || spot.flop.contains(&r) {
                r = solver::deal(spot, &mut rng).1;
            }
        }
        if let Some(c) = river {
            r = c;
        }
        out.push(Runout::new(spot, t, r));
    }
    out
}

fn query(req: &Value, ev_too: bool) -> Result<Value, String> {
    let path = req["path"].as_str().ok_or("missing path")?;
    let (spot, stores) = load(path)?;
    let history: Vec<usize> =
        serde_json::from_value(req["history"].clone()).map_err(|e| e.to_string())?;
    let samples = req["samples"].as_u64().unwrap_or(200) as usize;
    // strategies on the flop and turn do not depend on later cards; sampling a few runouts
    // just keeps hands that one runout would block
    let ros = runouts(&spot, req, if ev_too { samples } else { 30 });
    let (idx, _) = walk(&spot, &stores, &ros[0], &history)?;
    let Node::Decision { player, labels, children, street } = &spot.tree.nodes[idx] else {
        unreachable!()
    };
    let p = *player;
    let n = spot.n(p);
    let st = stores[idx].as_ref().unwrap();
    let a = st.acts;
    let mut strat = vec![0f64; n * a];
    let mut reach_p = vec![0f64; n];
    let mut num = vec![0f64; n * a];
    let mut den = vec![0f64; n];
    let mut seen = vec![0usize; n];
    let mut m = vec![0f32; n];
    for ro in &ros {
        let (_, reach) = walk(&spot, &stores, ro, &history)?;
        let sigma = solver::strategy(st, &spot, ro, true);
        for &i in &ro.order[p] {
            seen[i] += 1;
            for k in 0..a {
                strat[i * a + k] += sigma[i * a + k] as f64;
            }
            reach_p[i] += reach[p][i] as f64;
        }
        if ev_too {
            // EV of each action = counterfactual value / opponents' reach mass
            let mut mass = vec![1f32; n];
            for q in 0..spot.players() {
                if q != p {
                    solver::Sweep::masses(&spot, ro, p, q, &reach[q], &mut m);
                    for &i in &ro.order[p] {
                        mass[i] *= m[i];
                    }
                }
            }
            for (k, &ch) in children.iter().enumerate() {
                let v = solver::ev(&spot, &stores, 0, ro, ch, p, &reach);
                for &i in &ro.order[p] {
                    num[i * a + k] += v[i] as f64;
                }
            }
            for &i in &ro.order[p] {
                den[i] += mass[i] as f64;
            }
        }
    }
    let mut hands = Vec::new();
    for i in 0..n {
        if seen[i] == 0 {
            continue;
        }
        let (c1, c2) = spot.cards(p, i);
        let c = seen[i] as f64;
        let probs: Vec<f64> = (0..a).map(|k| strat[i * a + k] / c).collect();
        let mut row = json!({"cards": [c1, c2], "reach": reach_p[i] / c, "strategy": probs});
        if ev_too {
            let evs: Vec<Value> = (0..a)
                .map(|k| {
                    if den[i] > 1e-12 {
                        json!(num[i * a + k] / den[i])
                    } else {
                        Value::Null
                    }
                })
                .collect();
            row["ev"] = json!(evs);
        }
        hands.push(row);
    }
    Ok(json!({"node": idx, "street": street, "player": p, "actions": labels,
              "runouts": ros.len(), "hands": hands}))
}

/// Exact river re-solve for a river decision reached by `history` (see solver::resolve).
fn resolve(req: &Value) -> Result<Value, String> {
    let path = req["path"].as_str().ok_or("missing path")?;
    let (spot, stores) = load(path)?;
    let history: Vec<usize> =
        serde_json::from_value(req["history"].clone()).map_err(|e| e.to_string())?;
    let (Some(turn), Some(river)) = (cards_opt(req, "turn"), cards_opt(req, "river")) else {
        return Err("resolve needs turn and river".into());
    };
    let iters = req["iters"].as_u64().unwrap_or(300);
    let ro = Runout::new(&spot, turn, river);
    // blueprint up to the first river decision
    let mut reach = solver::reach0(&spot, &ro);
    let mut idx = 0;
    let mut used = 0;
    loop {
        match &spot.tree.nodes[idx] {
            Node::Chance { child } => idx = *child,
            Node::Decision { street: 2, .. } => break,
            Node::Decision { player, children, .. } => {
                let k = *history.get(used).ok_or("history ends before the river")?;
                let st = stores[idx].as_ref().unwrap();
                let sigma = solver::strategy(st, &spot, &ro, true);
                for i in 0..spot.n(*player) {
                    reach[*player][i] *= sigma[i * st.acts + k];
                }
                idx = *children.get(k).ok_or("action out of range")?;
                used += 1;
            }
            _ => return Err("history ends at a terminal".into()),
        }
    }
    let root = idx;
    let sub = solver::resolve(&spot, root, &reach, &ro, iters);
    // the rest of the history inside the re-solved river
    for &k in &history[used..] {
        let Node::Decision { player, children, .. } = &spot.tree.nodes[idx] else {
            return Err("history ends at a terminal".into());
        };
        let st = sub[idx - root].as_ref().unwrap();
        let sigma = solver::strategy(st, &spot, &ro, true);
        for i in 0..spot.n(*player) {
            reach[*player][i] *= sigma[i * st.acts + k];
        }
        idx = *children.get(k).ok_or("action out of range")?;
    }
    let Node::Decision { player, labels, children, .. } = &spot.tree.nodes[idx] else {
        return Err("history ends at a terminal".into());
    };
    let p = *player;
    let n = spot.n(p);
    let st = sub[idx - root].as_ref().unwrap();
    let a = st.acts;
    let sigma = solver::strategy(st, &spot, &ro, true);
    let mut mass = vec![1f32; n];
    let mut m = vec![0f32; n];
    for q in 0..spot.players() {
        if q != p {
            solver::Sweep::masses(&spot, &ro, p, q, &reach[q], &mut m);
            for &i in &ro.order[p] {
                mass[i] *= m[i];
            }
        }
    }
    let vals: Vec<Vec<f32>> = children
        .iter()
        .map(|&ch| solver::ev(&spot, &sub, root, &ro, ch, p, &reach))
        .collect();
    let mut hands = Vec::new();
    for &i in &ro.order[p] {
        let (c1, c2) = spot.cards(p, i);
        let evs: Vec<Value> = (0..a)
            .map(|k| if mass[i] > 1e-12 { json!(vals[k][i] / mass[i]) } else { Value::Null })
            .collect();
        hands.push(json!({"cards": [c1, c2], "reach": reach[p][i],
                          "strategy": &sigma[i * a..i * a + a], "ev": evs}));
    }
    Ok(json!({"node": idx, "street": 2, "player": p, "actions": labels, "hands": hands,
              "resolved_from": root, "iters": iters}))
}

fn handle(req: &Value, out: &mut impl FnMut(Value)) -> Result<Value, String> {
    match req["cmd"].as_str().unwrap_or("") {
        "eval" => {
            let hands: Vec<Vec<u8>> =
                serde_json::from_value(req["hands"].clone()).map_err(|e| e.to_string())?;
            Ok(json!({"values": hands.iter().map(|h| eval::eval7(h)).collect::<Vec<_>>()}))
        }
        "solve" => solve(req, out),
        "query" => query(req, false),
        "ev" => query(req, true),
        "resolve" => resolve(req),
        c => Err(format!("unknown cmd {c:?}")),
    }
}

fn main() {
    let stdin = io::stdin();
    let stdout = io::stdout();
    for line in stdin.lock().lines() {
        let Ok(line) = line else { break };
        if line.trim().is_empty() {
            continue;
        }
        let req: Value = match serde_json::from_str(&line) {
            Ok(v) => v,
            Err(e) => {
                let mut o = stdout.lock();
                let _ = writeln!(o, "{}", json!({"error": format!("bad json: {e}")}));
                continue;
            }
        };
        let id = req["id"].clone();
        let mut emit = |mut v: Value| {
            v["id"] = id.clone();
            let mut o = stdout.lock();
            let _ = writeln!(o, "{v}");
            let _ = o.flush();
        };
        let res = handle(&req, &mut emit);
        match res {
            Ok(mut v) => {
                v["ok"] = json!(true);
                emit(v)
            }
            Err(e) => emit(json!({"error": e})),
        }
    }
}
