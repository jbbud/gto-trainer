//! gto-mw-solver: multiway (2-4 player) postflop solver for the GTO trainer, JSON lines on
//! stdin/stdout like gto-solver. Every response carries the request's `id`. Commands:
//!
//! - `eval`  {hands: [[7 cards]]}                         -> {values}
//! - `solve` {tree, board, ranges, iters, buckets, seed, floor, out, progress_every}
//!           streams {"event":"progress"} lines, then {elapsed, bytes}
//! - `node`  {path, history, turn, river, ev, samples, iters} -> per hand at the node: average
//!           strategy, reach, equity vs everyone still in, EV per action (with `ev`); every
//!           opponent's reach. River nodes come from an exact re-solve of the river (reach at
//!           the river from the blueprint), cached per river.
//! - `query` / `ev` / `resolve`: the same from the blueprint only (no / with EVs), or with a
//!           forced river re-solve (validation)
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
use std::rc::Rc;
use std::time::Instant;

use serde_json::{json, Value};

use solver::{Rng, Runout, Spot, Store};
use tree::{Node, RawTree, Tree};

const MAGIC: &[u8] = b"GTOMW2\n";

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
        // EVs for queries: action values over the second half of the solve
        solver::iterate(&spot, &mut stores, &ro, t, floor, 2 * t > iters);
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
        for x in st.avg.iter().chain(&st.ev_num).chain(&st.ev_den) {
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
        for x in st.avg.iter_mut().chain(st.ev_num.iter_mut()).chain(st.ev_den.iter_mut()) {
            f.read_exact(&mut buf).map_err(|e| e.to_string())?;
            *x = f32::from_le_bytes(buf);
        }
    }
    Ok((spot, stores))
}

/// A loaded solution.
struct Loaded {
    spot: Spot,
    stores: Vec<Option<Store>>,
}

/// An exact river re-solve: stores for the subtree rooted at `root`.
struct Resolved {
    root: usize,
    sub: Vec<Option<Store>>,
}

/// Small caches: bots and grading query the same solution (and river) many times in a hand.
#[derive(Default)]
struct Server {
    solutions: Vec<(String, Rc<Loaded>)>,
    resolves: Vec<(String, Rc<Resolved>)>,
}

const KEEP_SOLUTIONS: usize = 3;
const KEEP_RESOLVES: usize = 32;

impl Server {
    fn load(&mut self, path: &str) -> Result<Rc<Loaded>, String> {
        if let Some(k) = self.solutions.iter().position(|(p, _)| p == path) {
            let e = self.solutions.remove(k);
            let l = e.1.clone();
            self.solutions.push(e);
            return Ok(l);
        }
        let (spot, stores) = load(path)?;
        let l = Rc::new(Loaded { spot, stores });
        self.solutions.push((path.to_string(), l.clone()));
        if self.solutions.len() > KEEP_SOLUTIONS {
            self.solutions.remove(0);
        }
        Ok(l)
    }
}

/// Where a history leads: the node, every player's reach, who has folded, and (if it passed
/// into the river) the re-solved river used for the river part.
struct Reached {
    idx: usize,
    reach: Vec<Vec<f32>>,
    folded: Vec<bool>,
    resolved: Option<Rc<Resolved>>,
}

fn is_fold(spot: &Spot, idx: usize, k: usize) -> bool {
    matches!(&spot.tree.nodes[idx], Node::Decision { labels, .. } if labels[k] == "fold")
}

/// Walks `history` under the blueprint; with `resolve_iters`, river decisions use an exact
/// re-solve of the river from the reach where it starts (cached per river).
fn walk_to(
    server: &mut Server,
    path: &str,
    l: &Loaded,
    ro: &Runout,
    history: &[usize],
    resolve_iters: Option<u64>,
    cards: (u8, u8),
) -> Result<Reached, String> {
    let spot = &l.spot;
    let mut reach = solver::reach0(spot, ro);
    let mut folded = vec![false; spot.players()];
    let mut resolved: Option<Rc<Resolved>> = None;
    let mut idx = 0;
    let mut used = 0;
    loop {
        match &spot.tree.nodes[idx] {
            Node::Chance { child } => idx = *child,
            Node::Decision { player, children, street, .. } => {
                if *street == 2 && resolved.is_none() {
                    if let Some(iters) = resolve_iters {
                        let key = format!("{path}|{:?}|{}|{}|{iters}", &history[..used], cards.0, cards.1);
                        let r = if let Some(k) = server.resolves.iter().position(|(x, _)| *x == key) {
                            server.resolves[k].1.clone()
                        } else {
                            let sub = solver::resolve(spot, idx, &reach, ro, iters);
                            let r = Rc::new(Resolved { root: idx, sub });
                            server.resolves.push((key, r.clone()));
                            if server.resolves.len() > KEEP_RESOLVES {
                                server.resolves.remove(0);
                            }
                            r
                        };
                        resolved = Some(r);
                    }
                }
                let Some(&k) = history.get(used) else {
                    return Ok(Reached { idx, reach, folded, resolved });
                };
                if k >= children.len() {
                    return Err(format!("action {k} out of range at node {idx}"));
                }
                let st = match &resolved {
                    Some(r) => r.sub[idx - r.root].as_ref().unwrap(),
                    None => l.stores[idx].as_ref().unwrap(),
                };
                let sigma = solver::strategy(st, spot, ro, true);
                for i in 0..spot.n(*player) {
                    reach[*player][i] *= sigma[i * st.acts + k];
                }
                if is_fold(spot, idx, k) {
                    folded[*player] = true;
                }
                idx = children[k];
                used += 1;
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

/// Node report: per-hand strategy, reach, equity vs everyone still in, and (with `ev_too`) EV
/// per action, averaged over the runouts; plus every opponent's reach. Modes: `blueprint`
/// (never re-solve), `resolve` (river must be re-solved), `auto` (re-solve on the river).
fn node(server: &mut Server, req: &Value, ev_too: bool, mode: &str) -> Result<Value, String> {
    let path = req["path"].as_str().ok_or("missing path")?;
    let l = server.load(path)?;
    let spot = &l.spot;
    let history: Vec<usize> =
        serde_json::from_value(req["history"].clone()).map_err(|e| e.to_string())?;
    let iters = req["iters"].as_u64().unwrap_or(300);
    // flop and turn EVs are read from the solve (tracked there); `sampled_ev` recomputes them
    // from `samples` runouts under the average strategies instead
    let sampled_ev = req["sampled_ev"].as_bool().unwrap_or(false);
    let samples = req["samples"].as_u64().unwrap_or(if sampled_ev { 200 } else { 30 }) as usize;
    let has_river = cards_opt(req, "river").is_some();
    let resolve_iters = match mode {
        "blueprint" => None,
        "resolve" if !has_river => return Err("resolve needs turn and river".into()),
        _ if has_river => Some(iters),
        _ => None,
    };
    // strategies on the flop and turn do not depend on later cards; sampling a few runouts
    // just keeps hands that one runout would block
    let ros = runouts(spot, req, samples);
    let mut items = Vec::with_capacity(ros.len());
    for ro in &ros {
        let r = walk_to(server, path, &l, ro, &history, resolve_iters, (ro.turn, ro.river))?;
        items.push(r);
    }
    let idx = items[0].idx;
    let Node::Decision { player, labels, children, street } = &spot.tree.nodes[idx] else {
        unreachable!()
    };
    if mode == "resolve" && *street != 2 {
        return Err("resolve needs a river node".into());
    }
    let p = *player;
    let np = spot.players();
    let n = spot.n(p);
    let a = labels.len();
    let live: Vec<usize> =
        (0..np).filter(|&q| q != p && !items[0].folded[q]).collect();
    let mut strat = vec![0f64; n * a];
    let mut reach_p = vec![0f64; n];
    let mut num = vec![0f64; n * a];
    let mut den = vec![0f64; n];
    let mut eq_sum = vec![0f64; n];
    let mut eq_cnt = vec![0usize; n];
    let mut seen = vec![0usize; n];
    let mut opp_reach: Vec<Vec<f64>> = (0..np).map(|q| vec![0f64; spot.n(q)]).collect();
    let mut opp_seen: Vec<Vec<usize>> = (0..np).map(|q| vec![0usize; spot.n(q)]).collect();
    let mut m = vec![0f32; n];
    for (ro, it) in ros.iter().zip(&items) {
        let (st, stores, offset) = match &it.resolved {
            Some(r) => (r.sub[idx - r.root].as_ref().unwrap(), &r.sub, r.root),
            None => (l.stores[idx].as_ref().unwrap(), &l.stores, 0),
        };
        let sigma = solver::strategy(st, spot, ro, true);
        for &i in &ro.order[p] {
            seen[i] += 1;
            for k in 0..a {
                strat[i * a + k] += sigma[i * a + k] as f64;
            }
            reach_p[i] += it.reach[p][i] as f64;
        }
        for q in 0..np {
            if q != p {
                for &j in &ro.order[q] {
                    opp_reach[q][j] += it.reach[q][j] as f64;
                    opp_seen[q][j] += 1;
                }
            }
        }
        // equity vs the players still in: pot share at a showdown now / their reach mass
        let mut live_m = vec![1f32; n];
        let mut sweeps = Vec::new();
        for &q in &live {
            let mut sw = solver::Sweep::new(n);
            sw.run(spot, ro, p, q, &it.reach[q]);
            for &i in &ro.order[p] {
                live_m[i] *= sw.m[i];
            }
            sweeps.push(sw);
        }
        for &i in &ro.order[p] {
            if live_m[i] <= 1e-12 {
                continue;
            }
            let mut share = 0f32;
            for mask in 0..(1u32 << sweeps.len()) {
                let mut w = 1f32;
                for (j, sw) in sweeps.iter().enumerate() {
                    w *= if mask & (1 << j) != 0 { sw.eq[i] } else { sw.lt[i] };
                }
                share += w / (mask.count_ones() + 1) as f32;
            }
            eq_sum[i] += (share / live_m[i]) as f64;
            eq_cnt[i] += 1;
        }
        let stored = it.resolved.is_none() && !st.ev_den.is_empty() && !sampled_ev;
        if ev_too && stored {
            for &i in &ro.order[p] {
                if let Some(e) = st.ev(n, ro, i) {
                    for k in 0..a {
                        num[i * a + k] += e[k] as f64;
                    }
                    den[i] += 1.0;
                }
            }
        } else if ev_too {
            // EV of each action = counterfactual value / all opponents' reach mass
            let mut mass = vec![1f32; n];
            for q in 0..np {
                if q != p {
                    solver::Sweep::masses(spot, ro, p, q, &it.reach[q], &mut m);
                    for &i in &ro.order[p] {
                        mass[i] *= m[i];
                    }
                }
            }
            for (k, &ch) in children.iter().enumerate() {
                let v = solver::ev(spot, stores, offset, ro, ch, p, &it.reach);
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
        let equity = if eq_cnt[i] > 0 { json!(eq_sum[i] / eq_cnt[i] as f64) } else { Value::Null };
        let mut row = json!({"cards": [c1, c2], "reach": reach_p[i] / c, "strategy": probs,
                             "equity": equity});
        if ev_too {
            let evs: Vec<Value> = (0..a)
                .map(|k| if den[i] > 1e-12 { json!(num[i * a + k] / den[i]) } else { Value::Null })
                .collect();
            row["ev"] = json!(evs);
        }
        hands.push(row);
    }
    let opponents: Vec<Value> = (0..np)
        .filter(|&q| q != p)
        .map(|q| {
            let hs: Vec<Value> = (0..spot.n(q))
                .filter(|&j| opp_seen[q][j] > 0 && opp_reach[q][j] > 0.0)
                .map(|j| {
                    let (c1, c2) = spot.cards(q, j);
                    json!([c1, c2, opp_reach[q][j] / opp_seen[q][j] as f64])
                })
                .collect();
            json!({"player": q, "folded": items[0].folded[q], "hands": hs})
        })
        .collect();
    Ok(json!({"node": idx, "street": street, "player": p, "actions": labels,
              "runouts": ros.len(), "hands": hands, "opponents": opponents,
              "resolved": items[0].resolved.is_some()}))
}

fn handle(server: &mut Server, req: &Value, out: &mut impl FnMut(Value)) -> Result<Value, String> {
    match req["cmd"].as_str().unwrap_or("") {
        "eval" => {
            let hands: Vec<Vec<u8>> =
                serde_json::from_value(req["hands"].clone()).map_err(|e| e.to_string())?;
            Ok(json!({"values": hands.iter().map(|h| eval::eval7(h)).collect::<Vec<_>>()}))
        }
        "solve" => solve(req, out),
        // `node`: what the trainer uses (river nodes re-solved); `ev` adds EVs
        "node" => node(server, req, req["ev"].as_bool().unwrap_or(false), "auto"),
        // validation: the blueprint alone, or a forced river re-solve
        "query" => node(server, req, false, "blueprint"),
        "ev" => node(server, req, true, "blueprint"),
        "resolve" => node(server, req, true, "resolve"),
        c => Err(format!("unknown cmd {c:?}")),
    }
}

fn main() {
    let stdin = io::stdin();
    let stdout = io::stdout();
    let mut server = Server::default();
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
        let res = handle(&mut server, &req, &mut emit);
        match res {
            Ok(mut v) => {
                v["ok"] = json!(true);
                emit(v)
            }
            Err(e) => emit(json!({"error": e})),
        }
    }
}
