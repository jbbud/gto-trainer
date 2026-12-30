//! 7-card hand evaluation. Cards are 0..51 = rank * 4 + suit (rank 0 = deuce .. 12 = ace),
//! the same encoding as the Python engine. Larger values are better hands; equal values tie.
//!
//! Value layout: category << 20 | five 4-bit ranks (most significant first). Categories:
//! 0 high card, 1 pair, 2 two pair, 3 trips, 4 straight, 5 flush, 6 full house, 7 quads,
//! 8 straight flush.

/// Top rank of the best straight in a 13-bit rank mask (the wheel counts as 5-high).
fn straight_top(mask: u16) -> Option<u32> {
    // bit 0 = ace played low, bit r + 1 = rank r
    let m = ((mask as u32) << 1) | ((mask as u32 >> 12) & 1);
    for top in (4..=13).rev() {
        let need = 0b11111u32 << (top - 4);
        if m & need == need {
            return Some(top - 1);
        }
    }
    None
}

/// The `n` highest ranks set in `mask`, as 4-bit fields, highest first, left-aligned to 5.
fn top_ranks(mask: u16, n: usize) -> u32 {
    let mut out = 0u32;
    let mut taken = 0;
    for r in (0..13).rev() {
        if taken == n {
            break;
        }
        if mask & (1 << r) != 0 {
            out = (out << 4) | r as u32;
            taken += 1;
        }
    }
    out << (4 * (5 - n))
}

fn pack(cat: u32, ranks: &[u32]) -> u32 {
    let mut v = 0u32;
    for k in 0..5 {
        v = (v << 4) | ranks.get(k).copied().unwrap_or(0);
    }
    (cat << 20) | v
}

pub fn eval7(cards: &[u8]) -> u32 {
    let mut suit = [0u16; 4];
    let mut count = [0u8; 13];
    for &c in cards {
        suit[(c & 3) as usize] |= 1 << (c >> 2);
        count[(c >> 2) as usize] += 1;
    }
    for &m in &suit {
        if m.count_ones() >= 5 {
            if let Some(top) = straight_top(m) {
                return pack(8, &[top]);
            }
            return (5 << 20) | top_ranks(m, 5);
        }
    }
    let all = suit[0] | suit[1] | suit[2] | suit[3];
    let (mut quads, mut trips, mut pairs) = (Vec::new(), Vec::new(), Vec::new());
    for r in (0..13u32).rev() {
        match count[r as usize] {
            4 => quads.push(r),
            3 => trips.push(r),
            2 => pairs.push(r),
            _ => {}
        }
    }
    let without = |used: &[u32]| -> u16 {
        let mut m = all;
        for &r in used {
            m &= !(1 << r);
        }
        m
    };
    if let Some(&q) = quads.first() {
        return pack(7, &[q, top_ranks(without(&[q]), 1) >> 16]);
    }
    if let Some(&t) = trips.first() {
        // full house: the best other trips or pair fills
        let fill = trips.get(1).copied().into_iter().chain(pairs.first().copied()).max();
        if let Some(p) = fill {
            return pack(6, &[t, p]);
        }
    }
    if let Some(top) = straight_top(all) {
        return pack(4, &[top]);
    }
    if let Some(&t) = trips.first() {
        let k = top_ranks(without(&[t]), 2);
        return pack(3, &[t, k >> 16, (k >> 12) & 15]);
    }
    if pairs.len() >= 2 {
        let (a, b) = (pairs[0], pairs[1]);
        return pack(2, &[a, b, top_ranks(without(&[a, b]), 1) >> 16]);
    }
    if let Some(&p) = pairs.first() {
        let k = top_ranks(without(&[p]), 3);
        return pack(1, &[p, k >> 16, (k >> 12) & 15, (k >> 8) & 15]);
    }
    top_ranks(all, 5)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn c(s: &str) -> u8 {
        let b = s.as_bytes();
        let r = "23456789TJQKA".find(b[0] as char).unwrap() as u8;
        let su = "cdhs".find(b[1] as char).unwrap() as u8;
        r * 4 + su
    }
    fn h(s: &str) -> u32 {
        eval7(&s.split(' ').map(c).collect::<Vec<_>>())
    }

    #[test]
    fn categories_order() {
        let sf = h("9h Th Jh Qh Kh 2c 3d");
        let quads = h("9h 9c 9d 9s Kh 2c 3d");
        let fh = h("9h 9c 9d Ks Kh 2c 3d");
        let fl = h("2h 5h 9h Jh Kh 2c 3d");
        let st = h("9h Tc Jd Qs Kh 2c 3d");
        let wheel = h("Ah 2c 3d 4s 5h 9c Kd");
        let trips = h("9h 9c 9d 2s Kh 4c 7d");
        let two = h("9h 9c Kd Ks 2h 4c 7d");
        let pair = h("9h 9c Kd Qs 2h 4c 7d");
        let high = h("9h Jc Kd Qs 2h 4c 7d");
        assert!(sf > quads && quads > fh && fh > fl && fl > st && st > wheel);
        assert!(wheel > trips && trips > two && two > pair && pair > high);
        assert_eq!(h("Ah 2h 3h 4h 5h 9c Kd") >> 20, 8); // steel wheel
        assert!(h("Ah Kc Qd Js Th 2c 3d") > h("Kh Qc Jd Ts 9h 2c 3d"));
        assert_eq!(h("Ah Ad Kc Kd Qh Qs 2c"), h("Ah Ad Kc Kd Qh 3s 2c")); // 3rd pair irrelevant
        assert!(h("Ah Ad Ac Kd Kh Qs Qc") == h("Ah Ad Ac Kd Kh 2s 3c"));
    }
}
