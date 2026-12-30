//! Chance-sampled vector CFR for N-player postflop spots.
//!
//! Each iteration deals one turn and one river card, then walks the betting tree once per
//! player with every player's whole range at once (vectors over that player's hands).
//! Strategies are stored per hand on the flop, per (turn card, hand) on the turn, and per
//! strength bucket on the river (hand strength vs the other players' starting ranges on that
//! exact board, cut into `buckets` equal slices). Regrets and the average strategy use linear
//! weights (iteration t counts t times); with `floor`, negative regrets are reset (CFR+).
//!
//! Showdowns and fold payoffs account for card removal against the hand being valued exactly.
//! Between two opponents it is ignored (assumed independent), so heads-up spots are exact
//! and 3-4 player spots are approximate.

use rayon::prelude::*;

use crate::eval::eval7;
use crate::tree::{Node, Tree};

pub struct Spot {
    pub tree: Tree,
    pub flop: [u8; 3],
    /// Every combo not touching the flop: (low card, high card).
    pub combos: Vec<(u8, u8)>,
    /// Per player: the combos (indices into `combos`) in their range.
    pub hands: Vec<Vec<usize>>,
    /// Per player: starting weight of each hand, normalized to sum 1.
    pub weight: Vec<Vec<f32>>,
    /// same[p][q][i]: index in q's hands of p's hand i, if q holds that combo too.
    pub same: Vec<Vec<Vec<Option<u32>>>>,
    pub buckets: usize,
}

/// Index of (a, b), a < b, among the 1326 two-card combos (a-major order, like Python).
pub fn pair_index(a: u8, b: u8) -> usize {
    let (a, b) = (a.min(b) as usize, a.max(b) as usize);
    a * (103 - a) / 2 + b - a - 1
}

impl Spot {
    pub fn new(
        tree: Tree,
        flop: [u8; 3],
        ranges1326: &[Vec<f64>],
        buckets: usize,
    ) -> Result<Spot, String> {
        let np = tree.players;
        if ranges1326.len() != np {
            return Err(format!("need {np} ranges"));
        }
        let mut combos = Vec::new();
        for a in 0..52u8 {
            for b in a + 1..52 {
                if !flop.contains(&a) && !flop.contains(&b) {
                    combos.push((a, b));
                }
            }
        }
        let (mut hands, mut weight) = (Vec::new(), Vec::new());
        for (p, r) in ranges1326.iter().enumerate() {
            if r.len() != 1326 {
                return Err(format!("range {p}: need 1326 weights"));
            }
            let mut h = Vec::new();
            let mut w = Vec::new();
            for (i, &(a, b)) in combos.iter().enumerate() {
                let x = r[pair_index(a, b)];
                if x > 0.0 {
                    h.push(i);
                    w.push(x as f32);
                }
            }
            let s: f32 = w.iter().sum();
            if s <= 0.0 {
                return Err(format!("range {p} is empty on this board"));
            }
            hands.push(h);
            weight.push(w.iter().map(|x| x / s).collect::<Vec<f32>>());
        }
        let mut pos = vec![vec![u32::MAX; combos.len()]; np];
        for p in 0..np {
            for (k, &c) in hands[p].iter().enumerate() {
                pos[p][c] = k as u32;
            }
        }
        let same = (0..np)
            .map(|p| {
                (0..np)
                    .map(|q| {
                        hands[p]
                            .iter()
                            .map(|&c| (pos[q][c] != u32::MAX).then_some(pos[q][c]))
                            .collect()
                    })
                    .collect()
            })
            .collect();
        Ok(Spot { tree, flop, combos, hands, weight, same, buckets: buckets.max(1) })
    }

    pub fn players(&self) -> usize {
        self.tree.players
    }

    pub fn n(&self, p: usize) -> usize {
        self.hands[p].len()
    }

    #[inline]
    pub fn cards(&self, p: usize, i: usize) -> (usize, usize) {
        let (a, b) = self.combos[self.hands[p][i]];
        (a as usize, b as usize)
    }
}

/// The dealt turn and river, with everything derived from them.
pub struct Runout {
    pub turn: u8,
    pub river: u8,
    /// Per player: hand blocked by the turn or river.
    pub blocked: Vec<Vec<bool>>,
    /// Per player: unblocked hands in ascending strength.
    pub order: Vec<Vec<usize>>,
    /// Per player: hand strength value per hand.
    pub rank: Vec<Vec<u32>>,
    /// Per player: river bucket per hand.
    pub bucket: Vec<Vec<u16>>,
}

impl Runout {
    pub fn new(spot: &Spot, turn: u8, river: u8) -> Runout {
        let np = spot.players();
        let nc = spot.combos.len();
        let mut blocked_c = vec![false; nc];
        let mut rank_c = vec![0u32; nc];
        let mut cards = [spot.flop[0], spot.flop[1], spot.flop[2], turn, river, 0, 0];
        for (i, &(a, b)) in spot.combos.iter().enumerate() {
            if a == turn || a == river || b == turn || b == river {
                blocked_c[i] = true;
                continue;
            }
            cards[5] = a;
            cards[6] = b;
            rank_c[i] = eval7(&cards);
        }
        let mut ro = Runout {
            turn,
            river,
            blocked: Vec::new(),
            order: Vec::new(),
            rank: Vec::new(),
            bucket: Vec::new(),
        };
        for p in 0..np {
            let blocked: Vec<bool> = spot.hands[p].iter().map(|&c| blocked_c[c]).collect();
            let rank: Vec<u32> = spot.hands[p].iter().map(|&c| rank_c[c]).collect();
            let mut order: Vec<usize> = (0..spot.n(p)).filter(|&i| !blocked[i]).collect();
            order.sort_by_key(|&i| rank[i]);
            ro.blocked.push(blocked);
            ro.rank.push(rank);
            ro.order.push(order);
        }
        // buckets: strength vs the other players' starting ranges combined (each weighted
        // equally), on this exact board
        let bk = spot.buckets as f32;
        for p in 0..np {
            let n = spot.n(p);
            let mut num = vec![0f32; n];
            let mut den = vec![0f32; n];
            let mut tmp = Sweep::new(n);
            for q in 0..np {
                if q == p {
                    continue;
                }
                tmp.run(spot, &ro, p, q, &spot.weight[q]);
                for &i in &ro.order[p] {
                    num[i] += tmp.lt[i] + 0.5 * tmp.eq[i];
                    den[i] += tmp.m[i];
                }
            }
            let mut b = vec![0u16; n];
            for &i in &ro.order[p] {
                let hs = if den[i] > 0.0 { num[i] / den[i] } else { 0.5 };
                b[i] = ((hs * bk) as usize).min(spot.buckets - 1) as u16;
            }
            ro.bucket.push(b);
        }
        ro
    }
}

/// For each unblocked hand i of player p, the weight of q's hands (weights `w`) sharing no
/// card with i that are weaker (lt), equally strong (eq), or anything (m).
pub struct Sweep {
    pub lt: Vec<f32>,
    pub eq: Vec<f32>,
    pub m: Vec<f32>,
}

impl Sweep {
    pub fn new(n: usize) -> Sweep {
        Sweep { lt: vec![0.0; n], eq: vec![0.0; n], m: vec![0.0; n] }
    }

    /// Masses only (no strength comparison).
    pub fn masses(spot: &Spot, ro: &Runout, p: usize, q: usize, w: &[f32], m: &mut [f32]) {
        let mut tot = 0f32;
        let mut card = [0f32; 52];
        for &j in &ro.order[q] {
            let (a, b) = spot.cards(q, j);
            tot += w[j];
            card[a] += w[j];
            card[b] += w[j];
        }
        let same = &spot.same[p][q];
        for &i in &ro.order[p] {
            let (a, b) = spot.cards(p, i);
            let s = same[i].map_or(0.0, |j| w[j as usize]);
            m[i] = (tot - card[a] - card[b] + s).max(0.0);
        }
    }

    pub fn run(&mut self, spot: &Spot, ro: &Runout, p: usize, q: usize, w: &[f32]) {
        Sweep::masses(spot, ro, p, q, w, &mut self.m);
        let same = &spot.same[p][q];
        let (rp, rq) = (&ro.rank[p], &ro.rank[q]);
        let (op, oq) = (&ro.order[p], &ro.order[q]);
        let mut below = 0f32;
        let mut below_c = [0f32; 52];
        let mut grp_c = [0f32; 52];
        let (mut i0, mut j) = (0usize, 0usize);
        while i0 < op.len() {
            let r = rp[op[i0]];
            let mut i1 = i0;
            while i1 < op.len() && rp[op[i1]] == r {
                i1 += 1;
            }
            while j < oq.len() && rq[oq[j]] < r {
                let h = oq[j];
                let (a, b) = spot.cards(q, h);
                below += w[h];
                below_c[a] += w[h];
                below_c[b] += w[h];
                j += 1;
            }
            let mut k = j;
            let mut grp = 0f32;
            while k < oq.len() && rq[oq[k]] == r {
                let h = oq[k];
                let (a, b) = spot.cards(q, h);
                grp += w[h];
                grp_c[a] += w[h];
                grp_c[b] += w[h];
                k += 1;
            }
            for &i in &op[i0..i1] {
                let (a, b) = spot.cards(p, i);
                let s = same[i].map_or(0.0, |x| w[x as usize]);
                self.lt[i] = (below - below_c[a] - below_c[b]).max(0.0);
                self.eq[i] = (grp - grp_c[a] - grp_c[b] + s).max(0.0);
            }
            for &h in &oq[j..k] {
                let (a, b) = spot.cards(q, h);
                grp_c[a] = 0.0;
                grp_c[b] = 0.0;
            }
            i0 = i1;
        }
    }
}

/// Regrets and average strategy of one decision node.
pub struct Store {
    pub street: u8,
    pub player: usize,
    pub acts: usize,
    pub regret: Vec<f32>,
    pub avg: Vec<f32>,
    /// Flop and turn: summed action values per slot and action, and summed opponents' reach
    /// mass per slot, over the iterations that track EVs (EV = num / den).
    pub ev_num: Vec<f32>,
    pub ev_den: Vec<f32>,
}

impl Store {
    #[inline]
    fn slot(&self, n: usize, ro: &Runout, i: usize) -> usize {
        match self.street {
            0 => i,
            1 => ro.turn as usize * n + i,
            _ => ro.bucket[self.player][i] as usize,
        }
    }
}

pub fn make_stores(spot: &Spot) -> Vec<Option<Store>> {
    spot.tree
        .nodes
        .iter()
        .map(|node| match node {
            Node::Decision { street, player, labels, .. } => {
                let n = spot.n(*player);
                let slots = match street {
                    0 => n,
                    1 => 52 * n,
                    _ => spot.buckets,
                };
                let len = slots * labels.len();
                let tracked = *street < 2;
                Some(Store {
                    street: *street,
                    player: *player,
                    acts: labels.len(),
                    regret: vec![0.0; len],
                    avg: vec![0.0; len],
                    ev_num: if tracked { vec![0.0; len] } else { Vec::new() },
                    ev_den: if tracked { vec![0.0; slots] } else { Vec::new() },
                })
            }
            _ => None,
        })
        .collect()
}

fn normalize(row: &[f32], out: &mut [f32]) {
    let tot: f32 = row.iter().map(|&x| x.max(0.0)).sum();
    let a = row.len() as f32;
    for (o, &x) in out.iter_mut().zip(row) {
        *o = if tot > 0.0 { x.max(0.0) / tot } else { 1.0 / a };
    }
}

/// Per-hand strategy of the node's player (n x acts, row-major) from regrets (`use_avg` =
/// false) or the average strategy.
pub fn strategy(st: &Store, spot: &Spot, ro: &Runout, use_avg: bool) -> Vec<f32> {
    let a = st.acts;
    let n = spot.n(st.player);
    let src = if use_avg { &st.avg } else { &st.regret };
    let mut out = vec![0f32; n * a];
    if st.street == 2 {
        let mut per = vec![0f32; spot.buckets * a];
        for b in 0..spot.buckets {
            normalize(&src[b * a..b * a + a], &mut per[b * a..b * a + a]);
        }
        for &i in &ro.order[st.player] {
            let b = ro.bucket[st.player][i] as usize;
            out[i * a..i * a + a].copy_from_slice(&per[b * a..b * a + a]);
        }
    } else {
        for &i in &ro.order[st.player] {
            let s = st.slot(n, ro, i) * a;
            normalize(&src[s..s + a], &mut out[i * a..i * a + a]);
        }
    }
    out
}

struct Ctx<'a> {
    spot: &'a Spot,
    ro: &'a Runout,
    weight: f32,
    floor: bool,
    track_ev: bool,
}

impl Store {
    /// EV per action for hand `i` (None until tracked or with no opponent mass).
    pub fn ev(&self, n: usize, ro: &Runout, i: usize) -> Option<Vec<f32>> {
        if self.ev_den.is_empty() {
            return None;
        }
        let s = self.slot(n, ro, i);
        let d = self.ev_den[s];
        (d > 1e-12).then(|| (0..self.acts).map(|k| self.ev_num[s * self.acts + k] / d).collect())
    }
}

fn terminal(spot: &Spot, ro: &Runout, node: &Node, p: usize, reach: &[Vec<f32>]) -> Vec<f32> {
    let n = spot.n(p);
    let np = spot.players();
    let mut out = vec![0f32; n];
    // all_m[i]: product over opponents of their reach mass compatible with hand i
    let mut all_m = vec![1f32; n];
    let mut folded_m = vec![1f32; n];
    let mut m = vec![0f32; n];
    let live: &[usize] = match node {
        Node::Showdown { live, .. } => live,
        _ => &[],
    };
    for q in 0..np {
        if q == p {
            continue;
        }
        Sweep::masses(spot, ro, p, q, &reach[q], &mut m);
        for &i in &ro.order[p] {
            all_m[i] *= m[i];
            if !live.contains(&q) {
                folded_m[i] *= m[i];
            }
        }
    }
    match node {
        Node::Fold { winner, x } => {
            let total = spot.tree.pot + x.iter().sum::<f64>();
            let gain = if *winner == p { total - x[p] } else { -x[p] } as f32;
            for &i in &ro.order[p] {
                out[i] = gain * all_m[i];
            }
        }
        Node::Showdown { live, x } => {
            let total = (spot.tree.pot + x.iter().sum::<f64>()) as f32;
            let xp = x[p] as f32;
            if !live.contains(&p) {
                for &i in &ro.order[p] {
                    out[i] = -xp * all_m[i];
                }
                return out;
            }
            let opps: Vec<usize> = live.iter().copied().filter(|&q| q != p).collect();
            let sweeps: Vec<Sweep> = opps
                .iter()
                .map(|&q| {
                    let mut s = Sweep::new(n);
                    s.run(spot, ro, p, q, &reach[q]);
                    s
                })
                .collect();
            let k = opps.len();
            for &i in &ro.order[p] {
                // pot share: sum over which live opponents tie (the rest are beaten)
                let mut share = 0f32;
                for mask in 0..(1u32 << k) {
                    let mut w = 1f32;
                    for (j, s) in sweeps.iter().enumerate() {
                        w *= if mask & (1 << j) != 0 { s.eq[i] } else { s.lt[i] };
                    }
                    share += w / (mask.count_ones() + 1) as f32;
                }
                out[i] = total * share * folded_m[i] - xp * all_m[i];
            }
        }
        _ => unreachable!(),
    }
    out
}

/// Depth (decision and chance nodes) down to which sibling subtrees run in parallel.
const PAR_DEPTH: u32 = 4;

/// Counterfactual values for `p`'s hands at node `idx`, updating `p`'s regrets below it.
/// `stores` covers exactly the subtree of `idx` (node ids `idx..tree.end[idx]`).
fn cfv(
    ctx: &Ctx,
    stores: &mut [Option<Store>],
    idx: usize,
    p: usize,
    reach: &[Vec<f32>],
    depth: u32,
) -> Vec<f32> {
    let spot = ctx.spot;
    let ro = ctx.ro;
    match &spot.tree.nodes[idx] {
        Node::Chance { child } => cfv(ctx, &mut stores[1..], *child, p, reach, depth + 1),
        node @ (Node::Fold { .. } | Node::Showdown { .. }) => terminal(spot, ro, node, p, reach),
        Node::Decision { player: q, children, .. } => {
            let q = *q;
            let (own, mut rest) = stores.split_first_mut().unwrap();
            let (sigma, a) = {
                let st = own.as_ref().unwrap();
                (strategy(st, spot, ro, false), st.acts)
            };
            let nq = spot.n(q);
            let mut jobs = Vec::with_capacity(children.len());
            for (k, &ch) in children.iter().enumerate() {
                let len = spot.tree.end[ch] - ch;
                let (mine, others) = std::mem::take(&mut rest).split_at_mut(len);
                rest = others;
                let mut r = reach.to_vec();
                for i in 0..nq {
                    r[q][i] *= sigma[i * a + k];
                }
                jobs.push((ch, mine, r));
            }
            let vals: Vec<Vec<f32>> = if depth < PAR_DEPTH {
                jobs.into_par_iter()
                    .map(|(ch, sl, r)| cfv(ctx, sl, ch, p, &r, depth + 1))
                    .collect()
            } else {
                jobs.into_iter().map(|(ch, sl, r)| cfv(ctx, sl, ch, p, &r, depth + 1)).collect()
            };
            let n = spot.n(p);
            if q != p {
                let mut total = vec![0f32; n];
                for v in &vals {
                    for i in 0..n {
                        total[i] += v[i];
                    }
                }
                return total;
            }
            let mut node_v = vec![0f32; n];
            for &i in &ro.order[p] {
                node_v[i] = (0..a).map(|k| sigma[i * a + k] * vals[k][i]).sum();
            }
            let st = own.as_mut().unwrap();
            let w = ctx.weight;
            for &i in &ro.order[p] {
                let s = st.slot(n, ro, i) * a;
                for k in 0..a {
                    st.regret[s + k] += w * (vals[k][i] - node_v[i]);
                    st.avg[s + k] += w * reach[p][i] * sigma[i * a + k];
                }
            }
            if ctx.floor {
                for &i in &ro.order[p] {
                    let s = st.slot(n, ro, i) * a;
                    for x in &mut st.regret[s..s + a] {
                        if *x < 0.0 {
                            *x = 0.0;
                        }
                    }
                }
            }
            if ctx.track_ev && !st.ev_den.is_empty() {
                let mut mass = vec![1f32; n];
                let mut m = vec![0f32; n];
                for q in 0..spot.players() {
                    if q != p {
                        Sweep::masses(spot, ro, p, q, &reach[q], &mut m);
                        for &i in &ro.order[p] {
                            mass[i] *= m[i];
                        }
                    }
                }
                for &i in &ro.order[p] {
                    let s = st.slot(n, ro, i);
                    st.ev_den[s] += mass[i];
                    for k in 0..a {
                        st.ev_num[s * a + k] += vals[k][i];
                    }
                }
            }
            node_v
        }
    }
}

/// SplitMix64: small, seedable, good enough for dealing cards.
pub struct Rng(pub u64);

impl Rng {
    pub fn next(&mut self) -> u64 {
        self.0 = self.0.wrapping_add(0x9E37_79B9_7F4A_7C15);
        let mut z = self.0;
        z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
        z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
        z ^ (z >> 31)
    }
    pub fn below(&mut self, k: usize) -> usize {
        (self.next() % k as u64) as usize
    }
}

pub fn deal(spot: &Spot, rng: &mut Rng) -> (u8, u8) {
    let deck: Vec<u8> = (0..52u8).filter(|c| !spot.flop.contains(c)).collect();
    let t = deck[rng.below(deck.len())];
    let rest: Vec<u8> = deck.into_iter().filter(|&c| c != t).collect();
    (t, rest[rng.below(rest.len())])
}

/// Starting reach (range weights, zero where the runout blocks a hand).
pub fn reach0(spot: &Spot, ro: &Runout) -> Vec<Vec<f32>> {
    (0..spot.players())
        .map(|p| {
            spot.weight[p]
                .iter()
                .enumerate()
                .map(|(i, &w)| if ro.blocked[p][i] { 0.0 } else { w })
                .collect()
        })
        .collect()
}

/// One iteration (all players traverse the same dealt runout).
pub fn iterate(
    spot: &Spot,
    stores: &mut [Option<Store>],
    ro: &Runout,
    t: u64,
    floor: bool,
    track_ev: bool,
) {
    let ctx = Ctx { spot, ro, weight: t as f32, floor, track_ev };
    let r0 = reach0(spot, ro);
    for p in 0..spot.players() {
        cfv(&ctx, stores, 0, p, &r0, 0);
    }
}

/// Counterfactual values for `p`'s hands at the subtree `idx` under the average strategies,
/// for one runout (unnormalized, like `cfv`).
/// `stores[k]` belongs to node `offset + k` (offset 0: the whole tree; a re-solve passes
/// its subtree root).
pub fn ev(
    spot: &Spot,
    stores: &[Option<Store>],
    offset: usize,
    ro: &Runout,
    idx: usize,
    p: usize,
    reach: &[Vec<f32>],
) -> Vec<f32> {
    let n = spot.n(p);
    match &spot.tree.nodes[idx] {
        Node::Chance { child } => ev(spot, stores, offset, ro, *child, p, reach),
        node @ (Node::Fold { .. } | Node::Showdown { .. }) => terminal(spot, ro, node, p, reach),
        Node::Decision { player: q, children, .. } => {
            let st = stores[idx - offset].as_ref().unwrap();
            let a = st.acts;
            let sigma = strategy(st, spot, ro, true);
            let nq = spot.n(*q);
            let vals: Vec<Vec<f32>> = children
                .par_iter()
                .enumerate()
                .map(|(k, &ch)| {
                    let mut r = reach.to_vec();
                    for i in 0..nq {
                        r[*q][i] *= sigma[i * a + k];
                    }
                    ev(spot, stores, offset, ro, ch, p, &r)
                })
                .collect();
            let mut total = vec![0f32; n];
            for (k, v) in vals.iter().enumerate() {
                for i in 0..n {
                    total[i] += if *q == p { sigma[i * a + k] * v[i] } else { v[i] };
                }
            }
            total
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::tree::{RawTree, Tree};

    #[test]
    fn pair_index_is_a_bijection() {
        let mut seen = vec![false; 1326];
        for a in 0..52u8 {
            for b in a + 1..52 {
                let i = pair_index(a, b);
                assert!(!seen[i]);
                seen[i] = true;
            }
        }
        assert!(seen.iter().all(|&x| x));
    }

    #[test]
    fn sweep_matches_brute_force() {
        let raw: RawTree = serde_json::from_str(
            r#"{"players":2,"pot":100,"stack":100,"nodes":[
                {"k":"d","s":0,"p":0,"a":["check","bet 50"],"c":[1,2]},
                {"k":"s","l":[0,1],"x":[0,0]},{"k":"f","w":0,"x":[50,0]}]}"#,
        )
        .unwrap();
        let tree = Tree::from_raw(raw).unwrap();
        let mut rng = Rng(3);
        let ranges: Vec<Vec<f64>> = (0..2)
            .map(|_| (0..1326).map(|_| if rng.below(3) == 0 { 0.0 } else { 1.0 + rng.below(5) as f64 }).collect())
            .collect();
        let spot = Spot::new(tree, [0, 13, 26], &ranges, 50).unwrap();
        let ro = Runout::new(&spot, 39, 51);
        let w = &spot.weight[1];
        let mut s = Sweep::new(spot.n(0));
        s.run(&spot, &ro, 0, 1, w);
        for &i in &ro.order[0] {
            let (a, b) = spot.cards(0, i);
            let (mut lt, mut eq, mut m) = (0f64, 0f64, 0f64);
            for &j in &ro.order[1] {
                let (c, d) = spot.cards(1, j);
                if c == a || c == b || d == a || d == b {
                    continue;
                }
                let x = w[j] as f64;
                m += x;
                if ro.rank[1][j] < ro.rank[0][i] {
                    lt += x;
                } else if ro.rank[1][j] == ro.rank[0][i] {
                    eq += x;
                }
            }
            assert!((s.lt[i] as f64 - lt).abs() < 1e-5, "lt");
            assert!((s.eq[i] as f64 - eq).abs() < 1e-5, "eq");
            assert!((s.m[i] as f64 - m).abs() < 1e-5, "m");
        }
    }
}

/// River re-solve: exact per-hand strategies for the river subtree rooted at `root` (a river
/// decision), on one fully dealt board, from every player's reach there under the blueprint.
/// Deterministic (children run in parallel but are combined in a fixed order).
pub fn resolve(
    spot: &Spot,
    root: usize,
    reach: &[Vec<f32>],
    ro: &Runout,
    iters: u64,
) -> Vec<Option<Store>> {
    let end = spot.tree.end[root];
    let mut stores: Vec<Option<Store>> = spot.tree.nodes[root..end]
        .iter()
        .map(|node| match node {
            Node::Decision { player, labels, .. } => {
                let len = spot.n(*player) * labels.len();
                // street 0 = one strategy slot per hand
                Some(Store {
                    street: 0,
                    player: *player,
                    acts: labels.len(),
                    regret: vec![0.0; len],
                    avg: vec![0.0; len],
                    ev_num: Vec::new(),
                    ev_den: Vec::new(),
                })
            }
            _ => None,
        })
        .collect();
    let norm: Vec<Vec<f32>> = reach
        .iter()
        .map(|r| {
            let s: f32 = r.iter().sum();
            r.iter().map(|x| if s > 0.0 { x / s } else { 0.0 }).collect()
        })
        .collect();
    for t in 1..=iters {
        let ctx = Ctx { spot, ro, weight: t as f32, floor: false, track_ev: false };
        for p in 0..spot.players() {
            cfv(&ctx, &mut stores, root, p, &norm, 0);
        }
    }
    stores
}
