import json
import logging
import re
import unicodedata

# Heavy48-D: fullwidth (ｐａｓｓｗｏｒｄ) and Cyrillic/Greek
# homoglyph (tokеn) spellings dodged every ASCII key judge in the
# log/Sentry/sales/OG lanes. Fold before judging: NFKC (fullwidth
# -> ASCII), homoglyph lookalikes -> Latin, format chars dropped.
_HOMOGLYPHS = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p",
    "\u0441": "c", "\u0445": "x", "\u0443": "y", "\u0456": "i",
    "\u0455": "s", "\u03b1": "a", "\u03bf": "o", "\u03c1": "p",
    "\u03c7": "x", "\u03bd": "v",
    # Heavy49-D: uppercase Cyrillic/Greek homoglyphs (P\u0410SSWORD,
    # TOK\u0415N), Greek tau/epsilon/iota/kappa (\u03c4oken, s\u03b5cret,
    # p\u03b9n, api_\u03baey), small-caps letters and the ideographic
    # full stop dodged the lowercase-only fold.
    "\u0410": "A", "\u0412": "B", "\u0415": "E", "\u041a": "K",
    "\u041c": "M", "\u041d": "H", "\u041e": "O", "\u0420": "P",
    "\u0421": "C", "\u0422": "T", "\u0425": "X", "\u0406": "I",
    "\u0405": "S", "\u043a": "k",
    "\u0391": "A", "\u0392": "B", "\u0395": "E", "\u0397": "H",
    "\u0399": "I", "\u039a": "K", "\u039c": "M", "\u039d": "N",
    "\u039f": "O", "\u03a1": "P", "\u03a4": "T", "\u03a7": "X",
    "\u03b5": "e", "\u03b9": "i", "\u03ba": "k", "\u03c4": "t",
    "\u03b7": "n", "\u03bc": "u",
    "\u1d00": "a", "\u0299": "b", "\u1d04": "c", "\u1d05": "d",
    "\u1d07": "e", "\u0493": "f", "\u0262": "g", "\u029c": "h",
    "\u026a": "i", "\u1d0a": "j", "\u1d0b": "k", "\u029f": "l",
    "\u1d0d": "m", "\u0274": "n", "\u1d0f": "o", "\u1d18": "p",
    "\u0280": "r", "\ua731": "s", "\u1d1b": "t", "\u1d1c": "u",
    "\u1d20": "v", "\u1d21": "w", "\u028f": "y", "\u1d22": "z",
    "\u3002": ".", "\uff61": ".",
    # Heavy50-D: o-slash / ae-ligature / eth / stroke letters
    # (passw\u00f8rd, em\u00e6il) dodged the diacritic strip.
    "\u00f8": "o", "\u00d8": "O", "\u00e6": "a",
    "\u00c6": "A", "\u00f0": "d", "\u0111": "d",
    "\u0142": "l",
    # Heavy51-D: IPA/dotless-i (p\u0131n, s\u0259cret, t\u0254ken),
    # Cyrillic te/en/em/ve (\u0442oken, pho\u043de) and Armenian
    # o (t\u0585ken) keys dodged the fold.
    "\u0131": "i", "\u0259": "e", "\u0251": "a",
    "\u025b": "e", "\u0254": "o",
    "\u028a": "u", "\u0442": "t", "\u043d": "n",
    "\u043c": "m", "\u0432": "b", "\u0585": "o",
    "\u0578": "n",
    # Heavy54-D: sharp-s (pa\u00dfword), Coptic lookalikes
    # (passw\u2c9frd, \u2c89mail), IPA turned/barred letters
    # (p\u0250ssword, t\u0275ken, p\u0268n, \u0283ecret,
    # si\u0261nature), Greek omega/beta (passw\u03c9rd,
    # \u03b2earer) and Cyrillic ghe (passwo\u0433d) dodged
    # every key judge.
    "\u00df": "ss", "\u1e9e": "SS", "\u0192": "f",
    "\u2c81": "a", "\u2c83": "b", "\u2c85": "r",
    "\u2c87": "d", "\u2c89": "e", "\u2c8f": "h",
    "\u2c93": "i", "\u2c95": "k", "\u2c97": "l",
    "\u2c99": "m", "\u2c9b": "n", "\u2c9f": "o",
    "\u2ca3": "p", "\u2ca5": "c", "\u2ca7": "t",
    "\u2ca9": "u", "\u2cad": "x", "\u2cb1": "w",
    "\u03e5": "f",
    "\u2c80": "A", "\u2c82": "B", "\u2c88": "E",
    "\u2c8e": "H", "\u2c92": "I", "\u2c94": "K",
    "\u2c98": "M", "\u2c9a": "N", "\u2c9e": "O",
    "\u2ca2": "P", "\u2ca4": "C", "\u2ca6": "T",
    "\u2ca8": "Y", "\u2cac": "X", "\u2cb0": "W",
    "\u0250": "a", "\u0258": "e", "\u0275": "o",
    "\u0268": "i", "\u0283": "s", "\u0261": "g",
    "\u028c": "a", "\u029a": "e", "\u028d": "w",
    "\u0279": "r", "\u027b": "r", "\u0287": "t",
    "\u0288": "t", "\u029e": "k", "\u0269": "i",
    "\u028b": "v", "\u028e": "y", "\u0273": "n",
    "\u0272": "n", "\u0271": "m", "\u026d": "l",
    "\u0282": "s", "\u0290": "z", "\u0291": "z",
    "\u0292": "z", "\u027e": "r",
    "\u03b2": "b", "\u0433": "r",
    # Heavy55-D: sigma/final-sigma (pa\u03c3\u03c3word),
    # Armenian seh (pa\u057d\u057dword), long-s
    # (pa\u017f\u017fword), thorn (\u00feassword), eng
    # (pho\u014be) and insular-s (\ua785ecret) respellings
    # dodged every key judge (heavy54-D residual).
    "\u03c3": "s", "\u03c2": "s", "\u057d": "s",
    "\u054d": "S", "\u017f": "s", "\u00fe": "p",
    "\u00de": "P", "\u014b": "n", "\u014a": "N",
    "\ua785": "s", "\ua784": "S",
    # Heavy56-D: lambda/theta/delta (emai\u03bb, t\u03b8ken,
    # \u03b4igest), Cyrillic el/de/ze/ts/che (emai\u043b,
    # passwor\u0434, pa\u0437\u0437word, \u0446ookie,
    # \u0447redential), Armenian pe/te/re/me/ne/ayb/ech
    # (\u057aassword, \u057foken, passwo\u0580d, e\u0574ail,
    # user\u0576ame, \u0561pi_key, s\u0565cret), Cherokee
    # (\u13e2assword, \u13a0pi_key, tok\u13acn, ph\u13c1ne)
    # and Latin/IPA (\u01a4assword, p\u01a8n, e\u026fai\u026d,
    # p\u028eone) respellings dodged every key judge
    # (heavy55-D residuals). Gamma/lambda-cap/phi and
    # Cyrillic sha/shcha/ef are ambiguous -- variant
    # readings below, not a single fold.
    "\u03bb": "l", "\u03b8": "o", "\u0398": "O",
    "\u03b4": "d",
    "\u043b": "l", "\u041b": "L", "\u0434": "d",
    "\u0414": "D", "\u0437": "s", "\u0417": "S",
    "\u0446": "c", "\u0426": "C", "\u0447": "c",
    "\u0427": "C",
    "\u057a": "p", "\u054a": "P", "\u057f": "t",
    "\u054f": "T", "\u0580": "r", "\u0540": "R",
    "\u0574": "m", "\u0544": "M", "\u0576": "n",
    "\u0546": "N", "\u0561": "a", "\u0531": "A",
    "\u0565": "e", "\u0535": "E",
    "\u13e2": "p", "\u13a0": "a", "\u13ac": "e",
    "\u13c1": "o", "\u13bb": "h", "\u13b7": "m",
    "\u13da": "s", "\u13df": "c",
    "\u01a4": "P", "\u01a5": "p", "\u01a8": "s",
    "\u01a9": "S", "\u026f": "m",
    # Heavy57-D: Greek zeta/xi, Cyrillic zhe/yu/ya/ie/yi/je,
    # Armenian f/v/h/l/i, Georgian (heavy56-D residual),
    # Cherokee beyond the folded subset + small letters,
    # Runic, Glagolitic, Lisu, Tifinagh and Canadian
    # syllabics respellings dodged every key judge.
    # Psi/upsilon/Armenian yi/Georgian in/man are ambiguous
    # -- variant readings below, not a single fold.
    "\u03b6": "s", "\u0396": "S", "\u03be": "e",
    "\u039e": "E",
    "\u0436": "w", "\u0416": "W", "\u044e": "u",
    "\u042e": "U", "\u044f": "r", "\u042f": "R",
    "\u0454": "e", "\u0404": "E", "\u0457": "i",
    "\u0407": "I", "\u0458": "j", "\u0408": "J",
    "\u0586": "f", "\u0556": "F", "\u057e": "v",
    "\u0555": "O",
    "\u054e": "V", "\u0570": "h", "\u056c": "l",
    "\u053c": "L", "\u056b": "i", "\u053b": "I",
    "\u10d0": "a", "\u10d1": "b", "\u10d2": "g",
    "\u10d3": "d", "\u10d4": "e", "\u10d5": "v",
    "\u10d6": "z", "\u10d7": "t", "\u10d9": "k",
    "\u10da": "l", "\u10dc": "n", "\u10dd": "o",
    "\u10de": "p", "\u10e0": "r", "\u10e1": "s",
    "\u10e2": "t", "\u10e3": "u", "\u10e4": "f",
    "\u10e5": "k", "\u10e7": "q", "\u10ea": "c",
    "\u10ec": "c", "\u10ee": "x", "\u10ef": "j",
    "\u10f0": "h", "\u10f6": "f",
    "\u10a0": "A", "\u10a1": "B", "\u10a2": "G",
    "\u10a3": "D", "\u10a4": "E", "\u10a5": "V",
    "\u10a6": "Z", "\u10a7": "T", "\u10a8": "I",
    "\u10a9": "K", "\u10aa": "L", "\u10ab": "M",
    "\u10ac": "N", "\u10ad": "O", "\u10ae": "P",
    "\u10b0": "R", "\u10b1": "S", "\u10b2": "T",
    "\u10b3": "U", "\u10b4": "F", "\u10b5": "K",
    "\u10b7": "Q", "\u10ba": "C", "\u10be": "X",
    "\u10bf": "J", "\u10c0": "H",
    "\u13a1": "e", "\u13a2": "i", "\u13a3": "o",
    "\u13a4": "u", "\u13a5": "v", "\u13a6": "g",
    "\u13a7": "k", "\u13ad": "h", "\u13b3": "l",
    "\u13b9": "m", "\u13be": "n", "\u13cd": "s",
    "\u13d3": "d", "\u13d4": "t", "\u13e9": "w",
    "\uab70": "a", "\uab71": "e", "\uab72": "i",
    "\uab73": "o", "\uab74": "u", "\uab75": "v",
    "\uab76": "g", "\uab77": "k", "\uab7d": "h",
    "\uab83": "l", "\uab89": "m", "\uab8e": "n",
    "\uab9d": "s", "\uaba3": "d", "\uaba4": "t",
    "\uabb2": "p", "\uabb9": "w", "\uab82": "v",
    "\u16a0": "f", "\u16a2": "u", "\u16a8": "a",
    "\u16b1": "r", "\u16b4": "k", "\u16b7": "g",
    "\u16b9": "w", "\u16ba": "h", "\u16be": "n",
    "\u16c1": "i", "\u16c3": "j", "\u16c8": "p",
    "\u16ca": "s", "\u16cd": "c", "\u16cf": "t",
    "\u16d2": "b", "\u16d6": "e", "\u16d7": "m",
    "\u16da": "l", "\u16de": "d", "\u16df": "o",
    "\u16ea": "x",
    "\u2c30": "a", "\u2c31": "b", "\u2c32": "v",
    "\u2c33": "g", "\u2c34": "d", "\u2c35": "e",
    "\u2c38": "z", "\u2c3b": "i", "\u2c3d": "k",
    "\u2c3e": "l", "\u2c3f": "m", "\u2c40": "n",
    "\u2c41": "o", "\u2c42": "p", "\u2c43": "r",
    "\u2c44": "s", "\u2c45": "t", "\u2c46": "u",
    "\u2c47": "f", "\u2c48": "h", "\u2c4c": "c",
    "\u2c00": "A", "\u2c01": "B", "\u2c02": "V",
    "\u2c03": "G", "\u2c04": "D", "\u2c05": "E",
    "\u2c08": "Z", "\u2c0b": "I", "\u2c0d": "K",
    "\u2c0e": "L", "\u2c0f": "M", "\u2c10": "N",
    "\u2c11": "O", "\u2c12": "P", "\u2c13": "R",
    "\u2c14": "S", "\u2c15": "T", "\u2c16": "U",
    "\u2c17": "F", "\u2c18": "H", "\u2c1c": "C",
    "\ua4d0": "b", "\ua4d1": "p", "\ua4d3": "d",
    "\ua4d4": "t", "\ua4d6": "g", "\ua4d7": "k",
    "\ua4d9": "j", "\ua4da": "c", "\ua4df": "m",
    "\ua4e0": "n", "\ua4e1": "l", "\ua4e2": "s",
    "\ua4e6": "h", "\ua4e9": "f", "\ua4ea": "w",
    "\ua4ee": "a", "\ua4f0": "e", "\ua4f2": "i",
    "\ua4f3": "o", "\ua4f4": "u",
    "\u2d30": "a", "\u2d31": "b", "\u2d33": "g",
    "\u2d37": "d", "\u2d3c": "f", "\u2d3d": "k",
    "\u2d40": "h", "\u2d49": "i", "\u2d4d": "l",
    "\u2d4e": "m", "\u2d4f": "n", "\u2d52": "p",
    "\u2d53": "u", "\u2d54": "r", "\u2d59": "s",
    "\u2d5c": "t", "\u2d61": "w", "\u2d62": "y",
    "\u2d63": "z", "\u2d66": "e", "\u2d67": "o",
    "\u1401": "e", "\u1403": "i", "\u1405": "o",
    "\u1406": "u", "\u140a": "a", "\u142f": "p",
    "\u1438": "pa", "\u144c": "t", "\u144e": "t",
    "\u146d": "k", "\u1472": "k", "\u1490": "c",
    "\u14aa": "m", "\u14c7": "n", "\u14da": "l",
    "\u14f4": "s", "\u1528": "y", "\u152d": "y",
    "\u1559": "f", "\u1417": "w",
})
# Heavy54-D: parenthesised letters (\u24ab\u249c\u24ae...) --
# NFKC turns them into "(p)(a)..." so the assignment token
# regex never anchors; fold them to plain letters BEFORE NFKC.
_HOMOGLYPHS.update(
    {0x249C + i: chr(97 + i) for i in range(26)})
# Heavy55-D: emoji-letter respellings (negative circled /
# negative squared / regional indicator, e.g. a
# negative-squared P + "assword") -- NFKC leaves all
# three ranges untouched, unlike circled/squared letters.
_EMOJI_LETTERS = {}
for _base in (0x1F150, 0x1F170, 0x1F1E6):
    _EMOJI_LETTERS.update(
        {_base + i: chr(65 + i) for i in range(26)})
_HOMOGLYPHS.update(_EMOJI_LETTERS)


def fold_parenthesized_letters(text) -> str:
    """Parenthesised-letter respellings -> plain letters.

    Free-text scrub lanes NFKC the whole value first, which
    would shred a parenthesised keyword into "(p)(a)..." before
    the assignment canonicalisation can judge it.
    """
    table = {0x249C + i: chr(97 + i) for i in range(26)}
    # Heavy55-D: emoji letters fold here too, before the
    # assignment token regex judges the keyword.
    table.update(_EMOJI_LETTERS)
    return str(text or "").translate(table)
# Heavy51-D: bidi/format marks (LRM/RLM/ALM, embeddings,
# invisible plus) inside a key/email/phone dodged the strip.
_FORMAT_CHARS = ("\u200b\u200c\u200d\ufeff\u2060\u00ad"
                 "\u200e\u200f\u061c\u202a\u202b\u202c"
                 "\u202d\u202e\u2064\u2066\u2067\u2068"
                 "\u2069\u180e")
# Heavy49-D: leet spellings (passw0rd, t0ken, ph0ne) dodged every
# key judge. Leet folding is opt-in for KEY judging only: folding
# a VALUE would eat the digits the phone-shape checks count.
# Heavy50-D: symbol leet (p@ssword, pa$$word, $ecret, @pi_key)
# dodged the digit-only leet fold.
_LEET = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a",
                       "5": "s", "7": "t", "@": "a", "$": "s",
                       # Heavy57-D: symbol leet (!/+/
                       # euro/pound/yen/cent) dodged the
                       # digit+@$ fold and the assignment
                       # token alphabet ($ecret=, p!n=).
                       "!": "i", "+": "t", "\u20ac": "e",
                       "\u00a3": "l", "\u00a5": "y",
                       "\u00a2": "c"})


def fold_key_text(text, leet=False) -> str:
    # Heavy54-D: translate before NFKC too -- parenthesised
    # letters only fold to plain letters pre-NFKC.
    folded = str(text or "").translate(_HOMOGLYPHS)
    folded = unicodedata.normalize("NFKC", folded)
    folded = folded.translate(_HOMOGLYPHS)
    folded = "".join(c for c in folded if c not in _FORMAT_CHARS)
    # Heavy49-D: accented / combining-mark spellings (p\u00e4ssword,
    # passwo\u0301rd) dodged the ASCII fragment alphabet; strip
    # diacritics before judging.
    folded = unicodedata.normalize(
        "NFC", "".join(
            c for c in unicodedata.normalize("NFKD", folded)
            if unicodedata.category(c) != "Mn"))
    if leet:
        folded = folded.translate(_LEET)
    return folded


# Heavy53-D: schwa-as-o/a respellings (passw\u0259rd, em\u0259il,
# p\u0259ssw\u0259rd, t\u0259k\u0259n) dodged every key judge --
# the fold maps \u0259->e only, so passw\u0259rd folded to the
# non-keyword "passwerd". Schwa is ambiguous (e/o/a), so key
# judging must try every reading; a single fold cannot. Variants
# are generated only when a schwa is present (normal keys keep
# the one-variant fast path).
_SCHWA_MARKERS = tuple(chr(0xE000 + i) for i in range(31))
# Heavy54-D: omega readings (o/w) join the schwa readings --
# passw\u03c9rd and pass\u03c9ord are both password respellings.
# Heavy55-D: pi / Cyrillic pe / wynn are ambiguous the same
# way (\u03c0in reads n, \u03c0assword reads p; pho\u043fe
# vs \u043fassword; pass\u01bford vs \u01bfhone), so they
# join the variant readings instead of a single fold.
_SCHWA_READINGS = (("e", "o", "a"), ("E", "O", "A"),
                   ("o", "w"), ("O", "W"),
                   ("n", "p"), ("N", "P"),
                   ("n", "p"), ("N", "P"),
                   ("w", "p"), ("W", "P"),
                   # Heavy56-D: gamma (passwo\u03b3d r /
                   # pass\u03b3ord w), lambda-cap (p\u039bssword
                   # a / emai\u039b l), phi (t\u03c6ken o /
                   # \u03c6one p), Cyrillic sha/shcha
                   # (pa\u0448\u0448word s / pass\u0448ord w)
                   # and ef (\u0444one p / \u0444ingerprint f).
                   ("r", "w"), ("R", "W"), ("a", "l"),
                   ("o", "p"), ("O", "P"), ("s", "w"),
                   ("S", "W"), ("s", "w"), ("S", "W"),
                   ("f", "p"), ("F", "P"), ("A", "D"),
                   # Heavy56 integrate fix-forward: turned-y
                   # (p\u028eone reads h, plain fold y) was
                   # claimed by heavy56-D but no variant
                   # reading landed; targeted union proof
                   # caught it.
                   ("y", "h"),
                   # Heavy57-D: psi (\u03c8assword p /
                   # cit\u03c8 y), upsilon (a\u03c5th u /
                   # \u03c5sername u, y reading kept),
                   # Armenian yi (\u0575sername y /
                   # \u0575mac h), Georgian in/man
                   # (p\u10d8n i / t\u10d8ken o,
                   # e\u10dbail m / p\u10dbssword a).
                   ("p", "y"), ("P", "Y"), ("u", "y"),
                   ("U", "Y"), ("y", "h"), ("i", "o"),
                   ("m", "a"), ("Y", "H"))
_VARIANT_CHARS = ("\u0259\u018f\u03c9\u03a9\u03c0\u03a0"
                  "\u043f\u041f\u01bf\u01f7"
                  "\u03b3\u0393\u039b\u03c6\u03a6\u0448\u0428"
                  "\u0449\u0429\u0444\u0424\u0394\u028e"
                  "\u03c8\u03a8\u03c5\u03a5\u0575\u10d8"
                  "\u10db\u0545")


def fold_key_variants(text, leet=False) -> tuple:
    raw = str(text or "")
    # Heavy57-D: leet 1/! read i (p1n/p!n) or l (te1/te!,
    # mobi1e) -- the single 1->i fold judged te1 as the
    # non-keyword "tei". Try the l reading too.
    if leet and ("1" in raw or "!" in raw):
        base = fold_key_variants(raw, leet=False)
        # base here is the non-leet variant set; re-fold each
        # with leet for the i reading, plus the l reading.
        variants = []
        for variant in base:
            variants.append(fold_key_text(variant, leet=True))
            variants.append(fold_key_text(
                variant.replace("1", "l").replace("!", "l"),
                leet=True))
        return tuple(dict.fromkeys(variants))
    if not any(c in raw for c in _VARIANT_CHARS):
        return (fold_key_text(raw, leet=leet),)
    marked = raw
    for _char, _marker in zip(_VARIANT_CHARS,
                              _SCHWA_MARKERS):
        marked = marked.replace(_char, _marker)
    folded = fold_key_text(marked, leet=leet)
    count = sum(folded.count(m) for m in _SCHWA_MARKERS)
    if count == 0:
        return (folded,)
    if count > 5:
        # Bound the product: uniform readings only (a key with
        # 6+ ambiguous letters is not a respelled keyword).
        variants = []
        for idx in range(3):
            variant = folded
            for marker, readings in zip(
                    _SCHWA_MARKERS, _SCHWA_READINGS):
                variant = variant.replace(
                    marker, readings[min(idx, len(readings) - 1)])
            variants.append(variant)
        return tuple(dict.fromkeys(variants))
    variants = [folded]
    for marker, readings in zip(_SCHWA_MARKERS, _SCHWA_READINGS):
        while any(marker in v for v in variants):
            variants = [
                v.replace(marker, r, 1) if marker in v else v
                for v in variants for r in readings]
            variants = list(dict.fromkeys(variants))
    return tuple(variants)


# Assignment-shaped free text (passw\u0259rd=...) canonicalises
# the keyword token before the assignment regex anchors it; with
# schwa the canonical form must be the sensitive reading, or the
# token becomes a non-keyword and the value rides verbatim.
_ASSIGNMENT_MARKERS = (
    "password", "passwd", "passphrase", "passcode", "passkey",
    "secret", "token", "otp", "pin", "code", "credential",
    "authorization", "cookie", "session", "signature", "sig",
    "jwt", "totp", "mnemonic", "hmac", "digest", "email",
    "phone", "whatsapp", "apikey", "privatekey", "seedphrase",
    "masterkey", "recoverykey",
    # Heavy56-D: PII assignment names canonicalise too, so a
    # respelled phone/username assignment anchors the PII
    # assignment scrub in Sentry + sales.
    "username", "name", "address", "iban", "cin",
    "passport", "dob", "latitude", "longitude", "plate",
    # Heavy57-D: PII parity names canonicalise too, so a
    # respelled lat/tel/mobile/city assignment anchors.
    "lat", "lng", "gps", "city", "street", "town",
    "postal", "zip", "tel", "mobile", "msisdn", "imei",
    "cvv", "cvc", "card", "salary", "birth", "licence",
    "license", "account", "wallet", "device",
    "fingerprint", "customer", "guest", "driver",
    "location", "coords", "coord", "bank", "national",
    "social",
    # Heavy58-D: fiscal/bank/identity names canonicalise too,
    # so a respelled tax_id/ice_number assignment anchors.
    "ssn", "tax", "vat", "ice", "cnss", "patente", "swift",
    "bic", "routing", "imsi", "mac", "puk", "maiden",
    "birthplace", "security", "backupcode", "recoverycode",
    "sortcode",
    # Heavy59-D: bearer-routing + special-category/financial
    # names canonicalise too, so a respelled webhook /
    # diagnosis / credit_score assignment anchors.
    "webhook", "subscription", "referral", "promo", "cursor",
    "search", "nonce", "forwarded", "endpoint", "callback",
    "redirect", "diagnosis", "medical", "blood", "allergy",
    "disability", "biometric", "voiceprint", "retina",
    "iris", "wage", "income", "credit", "debt", "loan",
    "mortgage", "pension", "religion", "ethnicity", "race",
    "gender", "orientation", "political",
)


def canonical_assignment_key(text, leet=True) -> str:
    variants = fold_key_variants(text, leet=leet)
    for variant in variants:
        compact = re.sub(r"[^a-z0-9]", "", variant.lower())
        if any(marker in compact for marker in _ASSIGNMENT_MARKERS):
            return variant
    return variants[0]
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit, urlunsplit


def _scrub_log_value(key, value):
    """Heavy46-D: defence-in-depth scrub for structured log fields.

    Sensitive keys mask whole; free text goes through the Sentry
    text scrub (email/phone/secret shapes); operational fields
    (client_ip, ids, duration) stay readable for triage.
    """
    from config.sentry import _is_sensitive_key, _scrub_text

    if isinstance(key, str) and key not in (
            "client_ip", "user_id", "tenant_id", "request_id",
            "duration_ms") and _is_sensitive_key(key):
        return REDACTED
    if isinstance(value, dict):
        return {k: _scrub_log_value(k, v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_scrub_log_value(None, v) for v in value]
    if isinstance(value, str):
        return _scrub_text(value)
    if isinstance(value, (bytes, bytearray)):
        return _scrub_text(bytes(value).decode("utf-8", "replace"))
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, int) and len(str(abs(value))) >= 9:
        return REDACTED
    if isinstance(value, float) and abs(value) >= 100_000_000:
        return REDACTED
    return value


class JsonFormatter(logging.Formatter):
    """Compact JSON formatter for production log shipping."""

    def format(self, record):
        # Heavy46-D: message/structured/exception rode verbatim;
        # one unscrubbed call site leaked PII/secrets to the log
        # shipper. Scrub here as the last line (call-site masks
        # stay). A scrub failure must not break logging.
        try:
            from config.sentry import _scrub_text
            message = _scrub_text(record.getMessage())
        except Exception:
            message = REDACTED
        payload = {
            "timestamp": self.formatTime(record, self.datefmt),
            "level": record.levelname,
            "logger": record.name,
            "message": message,
        }

        structured = getattr(record, "structured", None)
        if isinstance(structured, dict):
            for key, value in structured.items():
                try:
                    value = _scrub_log_value(key, value)
                except Exception:
                    value = REDACTED
                # Heavy47-D: PII can ride in the structured KEY
                # itself ({"alice@example.com": ...}); scrub it
                # like sentry dict keys (heavy42-D).
                safe_key = key
                if isinstance(key, str):
                    try:
                        from config.sentry import _scrub_text
                        safe_key = _scrub_text(key)
                    except Exception:
                        safe_key = REDACTED
                if safe_key in payload:
                    payload[f"context_{safe_key}"] = value
                else:
                    payload[safe_key] = value

        if record.exc_info:
            try:
                from config.sentry import _scrub_text
                payload["exception"] = _scrub_text(
                    self.formatException(record.exc_info))
            except Exception:
                payload["exception"] = REDACTED
        if record.stack_info:
            try:
                from config.sentry import _scrub_text
                payload["stack_info"] = _scrub_text(
                    self.formatStack(record.stack_info))
            except Exception:
                payload["stack_info"] = REDACTED

        return json.dumps(payload, ensure_ascii=True, default=str)


# Heavy24-E: bearer tokens also ride in the URL *path* (private-media signed
# URL, recipient track, unsubscribe, reservation-manage, referral, SPA
# /track/<token> and /r/<token>). Query redaction alone logged them verbatim
# in the structured http_request line -- a 300s KYC/proof credential anyone
# with log access could replay. Redact the segment after these prefixes.
SENSITIVE_QUERY_PARAMS = frozenset({
    "code", "phone", "token", "credential", "delivery_code",
    "password", "secret", "otp",
    "t", "session_id", "refresh_token", "access_token", "api_key",
    "pin", "signature", "sig", "email", "lat", "lng",
    # Heavy38-D: customer search terms (?q=/?search= carry the
    # name/phone/email an owner typed), the order number bearer
    # identifier, the opaque ledger cursor, and phone/name/
    # address spellings were logged verbatim.
    "q", "search", "order_number", "cursor",
    "phone_number", "customer_phone", "whatsapp", "name", "address",
    # Heavy39-D: the guest tracking bearer rides as ?t= (covered)
    # AND ?tracking_token= (menu tracking door) -- the long
    # spelling, session/auth/reset variants and customer-name /
    # tel / code spellings logged verbatim.
    "tracking_token", "guest_tracking_token", "session", "auth",
    "reset_token", "customer_name", "full_name", "tel", "mobile",
    "mobile_number", "otp_code", "verification_code",
    "client_secret", "bearer", "credential",
})

# Heavy39-D: exact-match keys miss every spelling variant
# (reset_token, customer_name, driver_phone...). A query key
# carrying one of these markers is sensitive whatever its exact
# spelling; over-redacting a log value is harmless.
_SENSITIVE_KEY_MARKERS = (
    "token", "secret", "password", "passwd", "otp", "phone",
    "email", "whatsapp", "address", "credential", "bearer",
    "session", "auth", "code", "pin", "name", "tel", "mobile",
    # Heavy40-D: precise-location spellings (lat/lng were exact
    # only), payment/identity bearers and search-term spellings
    # (q/search were exact only) logged verbatim.
    "latitude", "longitude", "gps", "plate", "iban", "rib",
    "cvv", "cvc", "card", "jwt", "apikey", "api_key",
    "private_key", "query", "keyword", "cin", "passport",
    "dob", "birth", "salary",
    # Heavy41-D: location/recipient/identity/voucher/device
    # spellings (?location=, ?customer=, ?voucher=, ?endpoint=)
    # logged verbatim.
    "location", "coord", "recipient", "contact", "customer",
    "guest", "driver", "rider", "voucher", "coupon", "promo",
    "referral", "device", "fingerprint", "endpoint",
    "subscription", "webhook", "nonce",
    # Heavy42-D: username/owner/client/member/geo/ip spellings.
    "username", "user", "owner", "client", "member", "employee",
    "visitor", "geo", "city",
    # Heavy43-D: split spellings + ip_addr/forwarded/redirect lanes.
    "e_mail", "whats_app", "pass_word", "ip_addr", "remote_addr",
    "forwarded", "redirect", "return_url",
    # Heavy47-D: encryption/signing key compounds (compact check
    # below catches dashed/dotted spellings).
    "encryption_key", "signing_key",
    # Heavy50-D: passphrase key logged verbatim.
    "passphrase",
    # Heavy51-D: passkey/seed/mnemonic/master/recovery/hmac/
    # digest keys logged verbatim.
    "passkey", "seed_phrase", "mnemonic", "master_key",
    "recovery_key", "hmac", "digest",
    # Heavy57-D: licence/license query keys logged verbatim
    # (sentry dict lane already judged them).
    "licence", "license",
    # Heavy59-D: special-category / financial-standing query
    # keys logged verbatim (diagnosis/medical/biometric/
    # credit_score/wage/religion...); long unambiguous names
    # substring-matched, short ones part-matched below so
    # grace/trace/research/credited stay readable.
    "diagnosis", "medical", "allergy", "allergies",
    "disability", "biometric", "voiceprint", "retina",
    "income", "mortgage", "pension", "religion",
    "religious", "ethnicity", "gender", "orientation",
    "political",
)

# Heavy43-D: part-matched query keys (substring would over-hit:
# "cell" in "cancelled", "bank" in "banking" is fine to redact but
# part matching keeps the benign lanes readable).
_SENSITIVE_QUERY_PARTS = frozenset({
    "mail", "gsm", "msisdn", "imei", "account", "wallet", "bank",
    "staff", "street", "town", "district", "quarter", "national",
    "social", "postal", "zip", "cell", "next", "link", "uri",
    "callback",
    # Heavy46-D: ip as a part (remote_ip / remoteIp); "tip" is a
    # different part and stays readable.
    "ip",
    # Heavy58-D: fiscal/bank/identity parts (tax_id, ice_number,
    # swift_code, mac_address...); part-matched so price/service
    # (ice), taxi (tax) and machine (mac) stay readable.
    "ssn", "tax", "vat", "ice", "cnss", "patente", "rc",
    "swift", "bic", "routing", "imsi", "mac", "puk", "maiden",
    "birthplace", "security",
    # Heavy59-D: short special-category/financial parts
    # (blood_type, wage_amount, debt, loan, race, iris) and
    # bearer-routing parts substring would over-hit
    # (research/promote/grace stay readable).
    "blood", "wage", "credit", "debt", "loan", "race", "iris",
    "promo", "search", "nonce",
})


def _is_sensitive_query_key(key) -> bool:
    # Heavy53-D: judge every schwa reading (passw\u0259rd).
    return any(_is_sensitive_query_variant(v)
               for v in fold_key_variants(key, leet=True))


def _is_sensitive_query_variant(folded) -> bool:
    # Heavy46-D: camelCase keys (nationalId, bankAccount, staffId,
    # remoteIp) dodged the part-matched set -- only snake_case was
    # split. Split camel humps (incl. IPAddress) before judging.
    _spaced = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", "_",
                     re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_",
                            folded.strip()))
    lowered = _spaced.lower()
    if lowered in SENSITIVE_QUERY_PARAMS or lowered == "ip":
        return True
    if lowered.replace("_", "").endswith("ipaddress"):
        return True
    if set(re.split(r"[^a-z0-9]+", lowered)) & _SENSITIVE_QUERY_PARTS:
        return True
    if any(marker in lowered for marker in _SENSITIVE_KEY_MARKERS):
        return True
    # Heavy47-D: dashed/dotted compounds (pass-word, api.key,
    # whats-app, private-key) dodged every substring marker --
    # judge the compacted key too (sentry parity, heavy43-D).
    compact = re.sub(r"[^a-z0-9]", "", lowered)
    return any(marker.replace("_", "") in compact
               for marker in _SENSITIVE_KEY_MARKERS)


def _is_pii_query_value(value) -> bool:
    """Heavy47-D: a benign key can still carry PII in the VALUE
    (ref=<phone>, utm_source=<email>, campaign=<letter-phone>,
    ref=<long-hex token>); key-only redaction logged it verbatim."""
    text = fold_key_text(value).strip()
    if not text:
        return False
    # Heavy50-D: literal escape email value (alice\u0040...).
    text = re.sub(
        r"\\u([0-9a-fA-F]{4})",
        lambda m: chr(int(m.group(1), 16))
        if not 0xD800 <= int(m.group(1), 16) <= 0xDFFF else " ",
        text)
    text = re.sub(
        r"\\x([0-9a-fA-F]{2})",
        lambda m: chr(int(m.group(1), 16)), text)
    # Heavy48-D: double-encoded (alice%2540example.com) and
    # (at)/(dot) / word at-dot email values under benign keys.
    # Heavy51-D: triple-encoded (alice%252540example.com) value.
    decoded = unquote(unquote(unquote(text)))
    if "@" in decoded and "." in decoded.split("@", 1)[-1]:
        return True
    if re.search(r"[^\s/@]+\s*(?:\[at\]|\(at\)|\{at\})\s*[^\s/@]+"
                 r"(?:\.|\s*\[dot\]\s*|\s*\(dot\)\s*"
                 r"|\s*\{dot\}\s*)[^\s/@.]+",
                 decoded, re.IGNORECASE):
        return True
    if re.search(r"[A-Za-z0-9._%+\-]+\s+at\s+[A-Za-z0-9\-]+"
                 r"\s+dot\s+[A-Za-z]{2,}", decoded, re.IGNORECASE):
        return True
    # Heavy50-D: named-entity (alice&commat;example&period;com),
    # at-plus-dotword (alice@example(dot)com), word-at with a
    # literal dot, spaced dot and middot/bullet domain emails
    # under a benign key logged verbatim.
    if re.search(r"[^\s/@]+(?:&commat;?|@)\s*[A-Za-z0-9\-]+"
                 r"(?:\s*\.\s*|\s*\(dot\)\s*|\s*\[dot\]\s*"
                 r"|\s*\{dot\}\s*|\s+dot\s+|&period;?"
                 r"|\u00b7|\u2022)[A-Za-z]{2,}",
                 decoded, re.IGNORECASE):
        return True
    if re.search(r"[A-Za-z0-9._%+\-]+\s+at\s+[A-Za-z0-9\-]+"
                 r"\.[a-z]{2,}", decoded):
        return True
    # Heavy51-D: angle-bracket <at>/<dot>, slug at-dot/at-TLD and
    # leading-zero entity emails under a benign key.
    if re.search(r"[^\s/@]+\s*(?:<at>|&#0*64;?|&#x0*40;?)\s*"
                 r"[^\s/@]+(?:\.|\s*<dot>\s*|&#0*46;?"
                 r"|&#x0*2e;?)[^\s/@.]+", decoded, re.IGNORECASE):
        return True
    if re.search(r"[-_]at[-_].+[-_]dot[-_][A-Za-z]{2,}$",
                 decoded, re.IGNORECASE):
        return True
    if re.search(r"[-_]at[-_].+[-_](?:com|net|org|io|info|biz)$",
                 decoded, re.IGNORECASE):
        return True
    if re.search(r"[-_]at[-_][A-Za-z0-9\-]+\.[a-z]{2,}$", decoded):
        return True
    # Heavy51-D: semicolon/colon grouped token value.
    if re.fullmatch(r"[A-Za-z0-9]{4,}(?:[;:][A-Za-z0-9]{4,}){3,}",
                    text) and sum(
            c.isalnum() for c in text) >= 32:
        return True
    if re.fullmatch(r"[0-9a-fA-F]{32,}", text):
        return True
    # Heavy49-D: a standalone long mixed-alphanumeric token
    # (base64-shaped, beyond the hex alphabet) under a benign key.
    # Heavy50-D: dotted/tilde long mixed token value.
    if re.fullmatch(r"[A-Za-z0-9_+/=.~-]{32,}", text) and any(
            c.isdigit() for c in text) and any(
            c.isalpha() for c in text):
        return True
    # Heavy48-D: grouped-hex token (abcd1234-ef567890-...) and an
    # embedded phone run (call0612345678now) under a benign key.
    if re.fullmatch(r"[0-9a-fA-F]{4,}(?:[-_ .][0-9a-fA-F]{4,}){3,}",
                    text) and sum(c.isdigit() or c in "abcdefABCDEF"
                                  for c in text) >= 32:
        return True
    if re.search(r"\d{9,}", text):
        return True
    digits = "".join(c for c in text if c.isdigit())
    if len(digits) < 9:
        return False
    # Heavy49-D: hash/en-dash/bullet/middot/apostrophe grouped
    # phones (06#12#..., 06\u201312\u2013...) dodged the separator set.
        # Heavy51-D: plus/bang/dollar/question/angle/bracket/
        # brace/times/divide/section/ellipsis separators.
    if all(c.isdigit()
           or c in "+()-. _,;:|~*\\#^%&=@!$?<>[]{}"
                   "\u00d7\u00f7\u00a7\u2026\u00b0\u2010"
                   "\u2011\u2212\u2013\u2014\u2022\u00b7'"
           for c in text):
        return True
    # Heavy48-D: separator letter-phone (06a-12b-34c-56d-78).
    # Heavy50-D: hash/space/dot separator letter-phone.
    # Heavy51-D: caret/plus/bang separator letter-phone.
    match = re.search(
        r"(?:\d{1,3}[A-Za-z][-_ #.^+$!?<>\[\]{}"
        r"\u00d7\u00f7\u00a7\u2026\\]?){3,}\d", text)
    return bool(match) and sum(
        c.isdigit() for c in match.group(0)) >= 9
_TOKEN_PATH_PREFIXES = (
    "/api/private-media/",
    "/api/unsubscribe/",
    "/api/track/",
    "/api/reservations/manage/",
    "/api/referral/",
    # Heavy38-D: order-number bearer identifiers in the path.
    "/api/order-status/",
    "/api/orders/",
    "/api/marketplace/order/",
    "/api/marketplace/track/",
    # Heavy39-D: the realtime order socket path carries the
    # order number bearer segment too.
    "/ws/order/",
    "/track/",
    "/r/",
    # Heavy42-D: SPA activation/reset token path segments.
    "/activate/",
    "/reset-password/",
)
REDACTED = "***"


def mask_email(email) -> str:
    """Domain-only email mask for logs (heavy24-D): full addresses are
    PII and must not land in app logs / Sentry extras; the domain is
    enough to triage a deliverability failure."""
    raw = str(email or "").strip()
    if "@" not in raw:
        return REDACTED
    domain = raw.rsplit("@", 1)[1].strip().lower()
    # Heavy38-D: a space/control-bearing "domain" rode into log
    # lines verbatim (log injection); only a hostname shape stays.
    if not domain or any(
            not (c.isascii() and (c.isalnum() or c in ".-"))
            for c in domain):
        return REDACTED
    return f"{REDACTED}@{domain}"


def redact_path(path: str) -> str:
    """Replace the token segment after a known bearer-token prefix."""
    if not path:
        return path or ""
    # Heavy39-D: case variants (/API/TRACK/...), doubled slashes
    # and percent-encoded separators (/api%2Ftrack%2F...) dodged
    # the exact-prefix match and logged the token verbatim (the
    # route 404s, the credential still lands in the log). Judge
    # the decoded, slash-collapsed, case-folded shape; return
    # the canonical prefix + redacted segment + tail.
    # Heavy40-D: backslash separators and dot segments
    # (/api/./track/..., /x/../api/track/...) dodged the prefix
    # match the same way. Fold backslashes, resolve dot segments
    # lexically, then judge.
    # Heavy50-D: a percent-separator phone segment
    # (06%12%34%56%78) decodes to control/digit soup (%34 is
    # "4") and dodged the decoded-segment judge, logging the
    # original verbatim. Judge raw segments first.
    # Heavy51-D: backslash-grouped phone segment -- judge the
    # raw segment before backslashes fold to separators.
    _raw_segs = str(path).split("/")
    _raw_changed = False
    for _i, _seg in enumerate(_raw_segs):
        if sum(c.isdigit() for c in _seg) >= 9 and all(
                c.isdigit()
                # Heavy51-D: bang/angle/bracket/times separators
                # and backslash phone segment.
                or c in "+()-. _,;:|~*#^%&=@!$?<>[]{}"
                        "\\\u00d7\u00f7\u00a7\u2026\u00b0"
                        "\u2010\u2011\u2212\u2013\u2014"
                        "\u2022\u00b7'"
                for c in _seg):
            _raw_segs[_i] = REDACTED
            _raw_changed = True
    if _raw_changed:
        path = "/".join(_raw_segs)
    raw = unquote(unquote(str(path))).replace("\\", "/")
    parts = []
    for seg in raw.split("/"):
        if seg == "..":
            if parts:
                parts.pop()
        elif seg != ".":
            parts.append(seg)
    normalized = re.sub(r"/+", "/", "/".join(parts))
    if raw.startswith("/") and not normalized.startswith("/"):
        normalized = "/" + normalized
    lowered = normalized.lower()
    # Heavy41-D: a relative token path (api/track/<token>, as a
    # Sentry breadcrumb/extra can carry) missed the leading-slash
    # prefixes and logged the bearer verbatim. Judge the rooted
    # shape; clean relative paths return unchanged below.
    if not lowered.startswith("/"):
        rooted = "/" + lowered.lstrip("/")
        for prefix in _TOKEN_PATH_PREFIXES:
            if rooted.startswith(prefix):
                normalized = "/" + normalized.lstrip("/")
                lowered = rooted
                break
    # Heavy43-D: a phone/email path SEGMENT outside the token
    # prefixes (/api/customers/0612345678/, by-phone/<phone>) logged
    # verbatim. Scrub such segments wherever they sit; clean paths
    # return the original spelling below.
    _segs = normalized.split("/")
    _changed = False
    for _i, _seg in enumerate(_segs):
        if not _seg:
            continue
        _digits = "".join(c for c in _seg if c.isdigit())
        _letter_seg = re.search(
            r"(?:\d{1,3}[A-Za-z][-_ #.^+$!?<>\[\]{}"
            r"\u00d7\u00f7\u00a7\u2026\\]?){3,}\d", _seg)
        if ("@" in _seg or re.search(
                # Heavy51-D: angle <at> and slug at-dot segment.
                r"[^\s/@]+(?:\[at\]|\(at\)|\{at\}|<at>)[^\s/@]+"
                r"|[-_]at[-_].+[-_]dot[-_]", _seg,
                re.IGNORECASE)
                # Heavy49-D: long mixed token segment.
                or (re.fullmatch(r"[A-Za-z0-9_+/=.~-]{32,}", _seg)
                    and any(c.isdigit() for c in _seg)
                    and any(c.isalpha() for c in _seg))
                # Heavy51-D: semicolon/colon grouped token
                # segment.
                or (re.fullmatch(
                    r"[A-Za-z0-9]{4,}(?:[;:][A-Za-z0-9]{4,}){3,}",
                    _seg) and sum(
                    c.isalnum() for c in _seg) >= 32)
                # Heavy48-D: separator letter-phone / grouped-hex
                # token segment outside the token prefixes.
                or (_letter_seg and sum(
                    c.isdigit() for c in _letter_seg.group(0)) >= 9)
                or (re.fullmatch(
                    r"[0-9a-fA-F]{4,}(?:[-_.][0-9a-fA-F]{4,}){3,}",
                    _seg) and len(_seg.replace("-", "").replace(
                        "_", "")) >= 32)
                # Heavy50-D: percent-decoded control separator
                # (06%1212...) broke the alphabet and the
                # original segment logged verbatim.
                or (len(_digits) >= 9 and all(
                    c.isdigit() or ord(c) < 0x20
                    or c in "+()-. _,;:|~*#^%&=@!$?<>[]{}"
                            "\\\u00d7\u00f7\u00a7\u2026"
                            "\u00b0\u2010\u2011\u2212\u2013"
                            "\u2014\u2022\u00b7'"
                    for c in _seg))):
            _segs[_i] = REDACTED
            _changed = True
    if _changed:
        normalized = "/".join(_segs)
        lowered = normalized.lower()
    for prefix in _TOKEN_PATH_PREFIXES:
        if lowered.startswith(prefix):
            rest = normalized[len(prefix):]
            if not rest:
                return path
            seg, sep, tail = rest.partition("/")
            if not seg:
                return path
            return prefix + REDACTED + (sep + tail if sep else "")
    return normalized if _changed else path


def redact_query_string(raw_qs: str) -> str:
    if not raw_qs:
        return ""
    try:
        # Heavy42-D: semicolon-joined params (;phone=...) hid the
        # sensitive pair inside the previous value.
        # Heavy43-D: pipe-joined params (|phone=...) hid the same
        # way; split only where a key= follows so benign pipe
        # values (filter=a|b) stay readable.
        # Heavy50-D: &commat;/&period; entities contain the
        # param separators themselves -- encode them first so
        # the pair (and its email value) stays intact to judge.
        _qs = re.sub(r"&commat;?", "%40", str(raw_qs),
                     flags=re.IGNORECASE)
        _qs = re.sub(r"&period;?", "%2E", _qs, flags=re.IGNORECASE)
        # Heavy51-D: leading-zero entities (&#064;) and &equals;
        # contain the separators themselves the same way.
        _qs = re.sub(r"&#0*64;?|&#x0*40;?", "%40", _qs,
                     flags=re.IGNORECASE)
        _qs = re.sub(r"&#0*46;?|&#x0*2e;?", "%2E", _qs,
                     flags=re.IGNORECASE)
        _qs = re.sub(r"&equals;?|&#0*61;?|&#x0*3d;?", "%3D", _qs,
                     flags=re.IGNORECASE)
        # Heavy51-D: semicolon grouped token value -- its
        # separators are param separators to the split below.
        _qs = re.sub(
            r"[A-Za-z0-9]{4,}(?:;[A-Za-z0-9]{4,}){3,}",
            lambda m: m.group(0).replace(";", "%3B"), _qs)
        pairs = parse_qsl(
            re.sub(r"\|(?=[A-Za-z_][\w.-]*=)", "&",
                   _qs.replace(";", "&")),
            keep_blank_values=True)
    except Exception:
        return ""
    return urlencode([
        (k, REDACTED if _is_sensitive_query_key(k)
         or _is_pii_query_value(v) else v)
        for k, v in pairs
    ])


def redact_url(url: str) -> str:
    """Redact token path segment + sensitive query values in a full URL
    or bare path (Sentry request/breadcrumb URLs)."""
    if not url:
        return url or ""
    try:
        parts = urlsplit(str(url))
    except Exception:
        return redact_path(str(url))
    # Heavy38-D: URL userinfo (user:password@host) survived into
    # Sentry/log URLs; keep only host[:port].
    netloc = parts.hostname or ""
    try:
        if parts.port:
            netloc = f"{netloc}:{parts.port}"
    except ValueError:
        pass
    return urlunsplit(parts._replace(
        netloc=netloc,
        path=redact_path(parts.path),
        query=redact_query_string(parts.query),
        fragment="",
    ))
