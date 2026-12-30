//! The betting tree, as built by the Python side (card-independent) and sent as JSON.
//!
//! ```json
//! {"players": 3, "pot": 650, "stack": 9800, "nodes": [
//!   {"k": "d", "s": 0, "p": 0, "a": ["check", "bet 215"], "c": [1, 2]},   decision
//!   {"k": "c", "s": 0, "c": [7]},                                          deal next street
//!   {"k": "f", "w": 1, "x": [0, 215, 0]},                                  all but w folded
//!   {"k": "s", "l": [0, 2], "x": [430, 0, 430]}                            showdown
//! ]}
//! ```
//! Node 0 is the root. `s` is the street (0 flop, 1 turn, 2 river), `x` each player's chips put
//! in on the streets the tree covers. A terminal pays share * (pot + sum x) - x[p].

use serde::Deserialize;

#[derive(Deserialize)]
pub struct RawNode {
    pub k: String,
    #[serde(default)]
    pub s: u8,
    #[serde(default)]
    pub p: usize,
    #[serde(default)]
    pub a: Vec<String>,
    #[serde(default)]
    pub c: Vec<usize>,
    #[serde(default)]
    pub w: usize,
    #[serde(default)]
    pub l: Vec<usize>,
    #[serde(default)]
    pub x: Vec<f64>,
}

#[derive(Deserialize)]
pub struct RawTree {
    pub players: usize,
    pub pot: f64,
    #[allow(dead_code)]
    pub stack: f64,
    pub nodes: Vec<RawNode>,
}

pub enum Node {
    Decision { street: u8, player: usize, labels: Vec<String>, children: Vec<usize> },
    Chance { child: usize },
    Fold { winner: usize, x: Vec<f64> },
    Showdown { live: Vec<usize>, x: Vec<f64> },
}

pub struct Tree {
    pub players: usize,
    pub pot: f64,
    pub nodes: Vec<Node>,
    /// One past the last node of each node's subtree. Subtrees are contiguous (preorder), so
    /// sibling subtrees own disjoint node ranges and can be traversed in parallel.
    pub end: Vec<usize>,
}

impl Tree {
    pub fn from_raw(raw: RawTree) -> Result<Tree, String> {
        let n = raw.players;
        if !(2..=4).contains(&n) {
            return Err(format!("players must be 2..4, got {n}"));
        }
        let len = raw.nodes.len();
        let mut nodes = Vec::with_capacity(len);
        for (i, r) in raw.nodes.into_iter().enumerate() {
            let bad = |m: &str| Err(format!("node {i}: {m}"));
            if r.c.iter().any(|&c| c <= i || c >= len) {
                return bad("children must come after their parent");
            }
            let node = match r.k.as_str() {
                "d" => {
                    if r.p >= n || r.a.len() < 2 || r.a.len() != r.c.len() || r.s > 2 {
                        return bad("bad decision");
                    }
                    Node::Decision { street: r.s, player: r.p, labels: r.a, children: r.c }
                }
                "c" => {
                    if r.c.len() != 1 {
                        return bad("chance needs one child");
                    }
                    Node::Chance { child: r.c[0] }
                }
                "f" => {
                    if r.w >= n || r.x.len() != n {
                        return bad("bad fold terminal");
                    }
                    Node::Fold { winner: r.w, x: r.x }
                }
                "s" => {
                    if r.l.len() < 2 || r.l.iter().any(|&p| p >= n) || r.x.len() != n {
                        return bad("bad showdown");
                    }
                    Node::Showdown { live: r.l, x: r.x }
                }
                k => return bad(&format!("unknown kind {k:?}")),
            };
            nodes.push(node);
        }
        let mut end = vec![0usize; len];
        for i in (0..len).rev() {
            let kids: &[usize] = match &nodes[i] {
                Node::Decision { children, .. } => children,
                Node::Chance { child } => std::slice::from_ref(child),
                _ => &[],
            };
            let mut next = i + 1;
            for &c in kids {
                if c != next {
                    return Err(format!("node {i}: children must be contiguous preorder subtrees"));
                }
                next = end[c];
            }
            end[i] = next;
        }
        if end.first() != Some(&len) {
            return Err("nodes unreachable from the root".into());
        }
        Ok(Tree { players: n, pot: raw.pot, nodes, end })
    }
}
