"""घर कर / पाणी कर (Bank Scanner) QR - छापताना स्वच्छ QR.

GP ने अपलोड केलेला QR फोटो/स्क्रीनशॉट असतो (राखाडी रेषा, बाजूला जास्त पांढरी जागा, मध्ये
लोगो...), त्यामुळे रिपोर्टच्या लहान चौकटीत QR चिन्ह लहान व धूसर छापलं जातं. इथे तो QR
वाचून (decode) त्याच अचूक मजकुरापासून (payload - एकही अक्षर न बदलता) नवीन स्वच्छ QR
बनवतो: error correction M, 4-module पांढरी किनार. चौकट/आकार CSS प्रमाणेच राहतो, फक्त
चित्र स्वच्छ. अपलोड केलेली फाईल कधीच बदलत नाही (नवीन PNG फक्त memory मध्ये).

वाचता आला नाही / कुठलीही शंका (ECI/Kanji, error correction अपुरं, नवा QR परत वाचल्यावर
तोच मजकूर नाही...) -> None, म्हणजे कॉलर मूळ फोटोच पूर्वीसारखा देतो.

फक्त Pillow + qrcode (Utility/fast_qr चे layout/mask टेबल्स) - cv2/zbar/numpy नाहीत, म्हणून
Windows 10 व Windows 7/8 (Python 3.7) दोन्ही exe मध्ये चालतं. सरळ (डिजिटल / स्क्रीनशॉट /
स्कॅन) QR साठी; तिरका फोटो वाचला नाही तर मूळ फोटोच.
"""
import io
import logging
import os
import re
import threading

import qrcode
from qrcode import constants
from qrcode.base import rs_blocks
from PIL import Image, ImageOps

from Utility import fast_qr

_EC_LEVELS = (constants.ERROR_CORRECT_M, constants.ERROR_CORRECT_L,
              constants.ERROR_CORRECT_Q, constants.ERROR_CORRECT_H)
_ALNUM = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ $%*+-./:"
_MAX_SIDE = 2000

# ---------------------------------------------------------------------------
# GF(256) Reed-Solomon (QR: primitive 0x11d, generator roots a^0..a^(n-1))
# ---------------------------------------------------------------------------
_EXP = [0] * 512
_LOG = [0] * 256
_x = 1
for _i in range(255):
    _EXP[_i] = _x
    _LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _EXP[_i] = _EXP[_i - 255]


def _mul(a, b):
    return 0 if a == 0 or b == 0 else _EXP[_LOG[a] + _LOG[b]]


def _div(a, b):
    if b == 0:
        raise ZeroDivisionError()
    return 0 if a == 0 else _EXP[(_LOG[a] + 255 - _LOG[b]) % 255]


def _pow(a, p):
    return _EXP[(_LOG[a] * p) % 255]


def _inv(a):
    return _EXP[255 - _LOG[a]]


def _p_scale(p, x):
    return [_mul(c, x) for c in p]


def _p_add(p, q):
    r = [0] * max(len(p), len(q))
    for i, c in enumerate(p):
        r[i + len(r) - len(p)] = c
    for i, c in enumerate(q):
        r[i + len(r) - len(q)] ^= c
    return r


def _p_mul(p, q):
    r = [0] * (len(p) + len(q) - 1)
    for j, b in enumerate(q):
        for i, a in enumerate(p):
            r[i + j] ^= _mul(a, b)
    return r


def _p_eval(p, x):
    y = p[0]
    for c in p[1:]:
        y = _mul(y, x) ^ c
    return y


def _p_div(dividend, divisor):   # divisor monic
    out = list(dividend)
    for i in range(len(dividend) - (len(divisor) - 1)):
        coef = out[i]
        if coef:
            for j in range(1, len(divisor)):
                if divisor[j]:
                    out[i + j] ^= _mul(divisor[j], coef)
    sep = -(len(divisor) - 1)
    return out[:sep], out[sep:]


def _syndromes(msg, nsym):
    return [0] + [_p_eval(msg, _pow(2, i)) for i in range(nsym)]


def _rs_correct(msg, nsym):
    """data codewords of one block (errors corrected) or None."""
    msg = list(msg)
    synd = _syndromes(msg, nsym)
    if max(synd) == 0:
        return msg[:-nsym]
    # Berlekamp-Massey
    err_loc, old_loc = [1], [1]
    for i in range(nsym):
        k = i + 1
        delta = synd[k]
        for j in range(1, len(err_loc)):
            delta ^= _mul(err_loc[-(j + 1)], synd[k - j])
        old_loc = old_loc + [0]
        if delta:
            if len(old_loc) > len(err_loc):
                new_loc = _p_scale(old_loc, delta)
                old_loc = _p_scale(err_loc, _inv(delta))
                err_loc = new_loc
            err_loc = _p_add(err_loc, _p_scale(old_loc, delta))
    while err_loc and err_loc[0] == 0:
        del err_loc[0]
    errs = len(err_loc) - 1
    if errs < 1 or errs * 2 > nsym:
        return None
    # Chien search
    rev = err_loc[::-1]
    n = len(msg)
    err_pos = [n - 1 - i for i in range(n) if _p_eval(rev, _pow(2, i)) == 0]
    if len(err_pos) != errs:
        return None
    # Forney
    coef_pos = [n - 1 - p for p in err_pos]
    e_loc = [1]
    for i in coef_pos:
        e_loc = _p_mul(e_loc, _p_add([1], [_pow(2, i), 0]))
    _, rem = _p_div(_p_mul(synd[::-1], e_loc), [1] + [0] * len(e_loc))
    err_eval = rem[::-1]
    xs = [_pow(2, -(255 - c)) for c in coef_pos]
    for i, xi in enumerate(xs):
        xi_inv = _inv(xi)
        prime = 1
        for j, xj in enumerate(xs):
            if j != i:
                prime = _mul(prime, 1 ^ _mul(xi_inv, xj))
        if prime == 0:
            return None
        y = _mul(xi, _p_eval(err_eval[::-1], xi_inv))
        msg[err_pos[i]] ^= _div(y, prime)
    if max(_syndromes(msg, nsym)) != 0:
        return None
    return msg[:-nsym]


# ---------------------------------------------------------------------------
# finder patterns
# ---------------------------------------------------------------------------
def _binary(img):
    """(bytes 1=dark, w, h) - Otsu threshold."""
    img = ImageOps.exif_transpose(img)
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        img = img.convert("RGBA")
        bg = Image.new("RGBA", img.size, (255, 255, 255, 255))
        bg.alpha_composite(img)
        img = bg
    g = img.convert("L")
    if max(g.size) > _MAX_SIDE:
        s = _MAX_SIDE / float(max(g.size))
        g = g.resize((max(1, int(g.size[0] * s)), max(1, int(g.size[1] * s))), Image.LANCZOS)
    hist = g.histogram()
    total = sum(hist)
    sum_all = sum(i * h for i, h in enumerate(hist))
    w_b = s_b = 0
    best, thr = -1.0, 128
    for t in range(256):
        w_b += hist[t]
        if w_b == 0:
            continue
        w_f = total - w_b
        if w_f == 0:
            break
        s_b += t * hist[t]
        m_b, m_f = s_b / float(w_b), (sum_all - s_b) / float(w_f)
        v = w_b * w_f * (m_b - m_f) ** 2
        if v > best:
            best, thr = v, t
    b = g.point(lambda p: 1 if p <= thr else 0).tobytes()
    return b, g.size[0], g.size[1]


def _ratio_ok(st):
    total = sum(st)
    if total < 7:
        return False
    m = total / 7.0
    v = m / 2.0
    return (abs(m - st[0]) < v and abs(m - st[1]) < v and abs(3 * m - st[2]) < 3 * v
            and abs(m - st[3]) < v and abs(m - st[4]) < v)


def _cross(px, w, h, cx, cy, vertical, max_count, ref_total):
    """centre along the other axis via a 1:1:3:1:1 run check, or None."""
    def dark(i):
        return px[(i * w + cx) if vertical else (cy * w + i)]
    pos, lim = (cy, h) if vertical else (cx, w)
    st = [0] * 5
    i = pos
    while i >= 0 and dark(i):
        st[2] += 1
        i -= 1
    if i < 0:
        return None
    while i >= 0 and not dark(i) and st[1] <= max_count:
        st[1] += 1
        i -= 1
    if i < 0 or st[1] > max_count:
        return None
    while i >= 0 and dark(i) and st[0] <= max_count:
        st[0] += 1
        i -= 1
    if st[0] > max_count:
        return None
    i = pos + 1
    while i < lim and dark(i):
        st[2] += 1
        i += 1
    if i == lim:
        return None
    while i < lim and not dark(i) and st[3] < max_count:
        st[3] += 1
        i += 1
    if i == lim or st[3] >= max_count:
        return None
    while i < lim and dark(i) and st[4] < max_count:
        st[4] += 1
        i += 1
    if st[4] >= max_count:
        return None
    total = sum(st)
    if 5 * abs(total - ref_total) >= 2 * ref_total or not _ratio_ok(st):
        return None
    return (i - st[4] - st[3] - st[2] / 2.0), total


_RUN = re.compile(b"\x01+|\x00+")


def _finders(px, w, h):
    cands = []   # [x, y, module, count]
    for y in range(h):
        row = px[y * w:(y + 1) * w]
        runs = [(m.start(), m.end() - m.start(), row[m.start()]) for m in _RUN.finditer(row)]
        for i in range(len(runs) - 4):
            if runs[i][2] != 1:
                continue
            st = [runs[i + k][1] for k in range(5)]
            if not _ratio_ok(st):
                continue
            total = sum(st)
            cx = runs[i + 2][0] + runs[i + 2][1] / 2.0
            r = _cross(px, w, h, int(cx), y, True, st[2], total)
            if r is None:
                continue
            cy, tv = r
            r2 = _cross(px, w, h, int(cx), int(cy), False, st[2], total)
            if r2 is None:
                continue
            cx, th = r2
            msize = (total + tv + th) / 21.0
            for c in cands:
                if abs(c[0] - cx) <= c[2] and abs(c[1] - cy) <= c[2] and abs(c[2] - msize) <= max(1.0, c[2] * 0.5):
                    n = c[3]
                    c[0] = (c[0] * n + cx) / (n + 1)
                    c[1] = (c[1] * n + cy) / (n + 1)
                    c[2] = (c[2] * n + msize) / (n + 1)
                    c[3] = n + 1
                    break
            else:
                cands.append([cx, cy, msize, 1])
    return cands


def _triples(cands):
    """(TL, TR, BL) candidates, best first."""
    pool = sorted(cands, key=lambda c: -c[3])[:12]
    out = []
    n = len(pool)
    for a in range(n):
        for b in range(a + 1, n):
            for c in range(b + 1, n):
                pts = [pool[a], pool[b], pool[c]]
                ms = [p[2] for p in pts]
                if max(ms) > 1.5 * min(ms):
                    continue
                def d(p, q):
                    return ((p[0] - q[0]) ** 2 + (p[1] - q[1]) ** 2) ** 0.5
                sides = [(d(pts[1], pts[2]), 0), (d(pts[0], pts[2]), 1), (d(pts[0], pts[1]), 2)]
                sides.sort()
                (s1, _), (s2, _), (s3, k) = sides
                if s1 < 7 * min(ms) or abs(s1 - s2) > 0.2 * s2 or abs(s3 - (s1 * s1 + s2 * s2) ** 0.5) > 0.15 * s3:
                    continue
                tl = pts[k]
                o1, o2 = [pts[i] for i in range(3) if i != k]
                cross = (o1[0] - tl[0]) * (o2[1] - tl[1]) - (o1[1] - tl[1]) * (o2[0] - tl[0])
                tr, bl = (o1, o2) if cross > 0 else (o2, o1)
                score = abs(s1 - s2) / s2 + abs(s3 - (s1 * s1 + s2 * s2) ** 0.5) / s3 - 0.01 * sum(p[3] for p in pts)
                out.append((score, tl, tr, bl))
    out.sort(key=lambda t: t[0])
    return [t[1:] for t in out[:4]]


# ---------------------------------------------------------------------------
# grid -> payload
# ---------------------------------------------------------------------------
def _sample(px, w, h, tl, tr, bl, n):
    m = (tl[2] + tr[2] + bl[2]) / 3.0
    ux, uy = (tr[0] - tl[0]) / (n - 7.0), (tr[1] - tl[1]) / (n - 7.0)
    vx, vy = (bl[0] - tl[0]) / (n - 7.0), (bl[1] - tl[1]) / (n - 7.0)
    off = 0.22 * m
    pts = ((0, 0), (off, 0), (-off, 0), (0, off), (0, -off))
    rows = []
    for r in range(n):
        bits = 0
        for c in range(n):
            u, v = c + 0.5 - 3.5, r + 0.5 - 3.5
            x0 = tl[0] + u * ux + v * vx
            y0 = tl[1] + u * uy + v * vy
            dark = 0
            for dx, dy in pts:
                xi, yi = int(x0 + dx), int(y0 + dy)
                if 0 <= xi < w and 0 <= yi < h:
                    dark += px[yi * w + xi]
            if dark >= 3:
                bits |= 1 << c
        rows.append(bits)
    return rows


def _popcount(x):
    return bin(x).count("1")


def _best_format(rows, version):
    """(mismatch ratio, ec, mask) by comparing every non-data module with the exact
    function patterns + format/version info qrcode draws for that (ec, mask)."""
    lay = fast_qr._layout(version, constants.ERROR_CORRECT_M)
    n = lay["n"]
    data_rows = [0] * n
    for r, bit in lay["cells"]:
        data_rows[r] |= bit
    full = (1 << n) - 1
    func = [full & ~d for d in data_rows]
    nfunc = sum(_popcount(f) for f in func)
    best = None
    for ec in _EC_LEVELS:
        for mask in range(8):
            fb = fast_qr._final_base(version, ec, mask)
            bad = sum(_popcount((rows[r] ^ fb[r]) & func[r]) for r in range(n))
            if best is None or bad < best[0]:
                best = (bad, ec, mask)
    return best[0] / float(nfunc), best[1], best[2]


def _read_payload(rows, version, ec, mask):
    lay = fast_qr._layout(version, ec)
    mrows = fast_qr._mask_rows(version, ec, mask)
    blocks = rs_blocks(version, ec)
    total = sum(b.total_count for b in blocks)
    bits = []
    for r, bit in lay["cells"][:total * 8]:
        bits.append(1 if ((rows[r] ^ mrows[r]) & bit) else 0)
    if len(bits) < total * 8:
        return None
    cw = [int("".join(str(b) for b in bits[i * 8:i * 8 + 8]), 2) for i in range(total)]
    # de-interleave
    dcs = [b.data_count for b in blocks]
    ecs = [b.total_count - b.data_count for b in blocks]
    data = [[] for _ in blocks]
    eccw = [[] for _ in blocks]
    k = 0
    for i in range(max(dcs)):
        for j in range(len(blocks)):
            if i < dcs[j]:
                data[j].append(cw[k])
                k += 1
    for i in range(max(ecs)):
        for j in range(len(blocks)):
            if i < ecs[j]:
                eccw[j].append(cw[k])
                k += 1
    stream = []
    for j in range(len(blocks)):
        fixed = _rs_correct(data[j] + eccw[j], ecs[j])
        if fixed is None:
            return None
        stream.extend(fixed)
    return _parse_segments(stream, version)


def _parse_segments(stream, version):
    bits = "".join(format(b, "08b") for b in stream)
    pos = [0]

    def take(k):
        if pos[0] + k > len(bits):
            raise ValueError("short")
        v = int(bits[pos[0]:pos[0] + k], 2)
        pos[0] += k
        return v
    size = 0 if version < 10 else (1 if version < 27 else 2)
    out = bytearray()
    try:
        while len(bits) - pos[0] >= 4:
            mode = take(4)
            if mode == 0:
                break
            if mode == 1:      # numeric
                cnt = take((10, 12, 14)[size])
                while cnt >= 3:
                    v = take(10)
                    if v > 999:
                        return None
                    out += ("%03d" % v).encode("ascii")
                    cnt -= 3
                if cnt == 2:
                    v = take(7)
                    if v > 99:
                        return None
                    out += ("%02d" % v).encode("ascii")
                elif cnt == 1:
                    v = take(4)
                    if v > 9:
                        return None
                    out += str(v).encode("ascii")
            elif mode == 2:    # alphanumeric
                cnt = take((9, 11, 13)[size])
                while cnt >= 2:
                    v = take(11)
                    if v >= 45 * 45:
                        return None
                    out += (_ALNUM[v // 45] + _ALNUM[v % 45]).encode("ascii")
                    cnt -= 2
                if cnt == 1:
                    v = take(6)
                    if v >= 45:
                        return None
                    out += _ALNUM[v].encode("ascii")
            elif mode == 4:    # byte
                cnt = take((8, 16, 16)[size])
                for _ in range(cnt):
                    out.append(take(8))
            else:              # ECI / Kanji / structured append / FNC1 -> मूळ फोटोच
                return None
    except ValueError:
        return None
    return bytes(out) if out else None


def decode_qr_image(img):
    """PIL image -> payload bytes, or None. उलटा (काळ्यावर पांढरा, उदा. PhonePe dark) QR सुद्धा वाचतो."""
    payload = _decode_plain(img)
    if payload is None:
        payload = _decode_plain_inverted(img)
    return payload


def _decode_plain_inverted(img):
    """उलट्या रंगाचा QR: पांढरी किनार सोडून फक्त QR चा भाग कापून, रंग उलटे करून, पांढरी
    quiet zone जोडून पुन्हा वाचतो. (अपलोड-fit पांढरी किनार उलटी केल्यास काळी चौकट बनते.)"""
    try:
        g = ImageOps.exif_transpose(img)
        if g.mode in ("RGBA", "LA") or (g.mode == "P" and "transparency" in g.info):
            g = g.convert("RGBA")
            bg = Image.new("RGBA", g.size, (255, 255, 255, 255))
            bg.alpha_composite(g)
            g = bg
        g = g.convert("L")
        for cut in (235, 250):
            box = g.point(lambda p: 255 if p < cut else 0).getbbox()
            if not box:
                continue
            sym = ImageOps.invert(g.crop(box))
            pad = max(8, int(max(sym.size) * 0.12))
            payload = _decode_plain(ImageOps.expand(sym, pad, fill=255))
            if payload:
                return payload
    except Exception:
        return None
    return None


def _decode_plain(img):
    px, w, h = _binary(img)
    cands = _finders(px, w, h)
    if len(cands) < 3:
        return None
    for tl, tr, bl in _triples(cands):
        m = (tl[2] + tr[2] + bl[2]) / 3.0
        dist = ((((tr[0] - tl[0]) ** 2 + (tr[1] - tl[1]) ** 2) ** 0.5) +
                (((bl[0] - tl[0]) ** 2 + (bl[1] - tl[1]) ** 2) ** 0.5)) / 2.0
        v0 = int(round((dist / m + 7 - 17) / 4.0))
        for v in (v0, v0 - 1, v0 + 1, v0 - 2, v0 + 2):
            if not 1 <= v <= 40:
                continue
            n = 17 + 4 * v
            rows = _sample(px, w, h, tl, tr, bl, n)
            ratio, ec, mask = _best_format(rows, v)
            if ratio > 0.08:
                continue
            payload = _read_payload(rows, v, ec, mask)
            if payload:
                return payload
    return None


def clean_png(payload, error_correction=constants.ERROR_CORRECT_M, border=4):
    """नवा स्वच्छ QR (त्याच bytes पासून), border-module किनार (नेहमी 4; N8 कप्पाभर QR साठी 2), ~640px PNG."""
    q = qrcode.QRCode(version=None, error_correction=error_correction, box_size=10, border=border)
    q.add_data(payload)
    q.make(fit=True)
    q.box_size = max(4, int(round(640.0 / (q.modules_count + 2 * border))))
    img = q.make_image(fill_color="black", back_color="white")
    if not isinstance(img, Image.Image):
        img = img.get_image()
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


_cache = {}
_lock = threading.Lock()


def clean_qr_png_for_file(path, border=4):
    """अपलोड केलेल्या QR फाईलचा स्वच्छ PNG (bytes) किंवा None (=> मूळ फाईलच द्या).
    (path, mtime, size) नुसार memory cache; फाईलला कधीच हात लावत नाही."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    key = (os.path.abspath(path), st.st_mtime_ns, st.st_size, border)
    with _lock:
        if key in _cache:
            return _cache[key]
        result = None
        try:
            with Image.open(path) as im:
                im.load()
                payload = decode_qr_image(im)
            if payload:
                png = clean_png(payload, border=border)
                # नवा QR परत वाचून तोच मजकूर आहे याची खात्री - नाहीतर मूळ फोटोच
                with Image.open(io.BytesIO(png)) as chk:
                    if decode_qr_image(chk) == payload:
                        result = png
                    else:
                        logging.warning("Bank QR clean: re-read mismatch, using original %s", path)
            else:
                logging.info("Bank QR clean: could not decode, using original %s", path)
        except Exception:
            logging.exception("Bank QR clean failed, using original %s", path)
            result = None
        _cache[key] = result
        return result
