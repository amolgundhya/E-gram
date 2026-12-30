"""मालमत्तेच्या सर्व QR कोड्ससाठी (नमुना-8 प्रिंट QR, नमुना-9/house QR, कचरा
sticker QR, नाव प्लेट QR) समान, वाचनीय plain-text मजकूर तयार करतो - JSON ऐवजी,
जेणेकरून कोणत्याही सामान्य QR स्कॅनर अ‍ॅपने स्कॅन केल्यावर माणसाला थेट वाचता यावं.

सर्व 4 ठिकाणी हाच एक function वापरायचा, जेणेकरून मजकुराचं स्वरूप कायम सुसंगत राहील.
"""
from Utility.area_display import area_text, fmt_side


# मालकाचे नाव QR मजकुरात दाखवायचं की नाही (Windows 10 प्रमाणे: होय).
QR_INCLUDE_OWNER_NAME = True


def _unit_label(unit: str) -> str:
    return "चौ.मी." if (unit or "").strip() == "sqm" else "चौ.फु."


def _fmt_num(value) -> str:
    try:
        v = float(value or 0)
    except (TypeError, ValueError):
        return "0"
    if v == int(v):
        return str(int(v))
    return ("%.2f" % v).rstrip("0").rstrip(".")


def build_gp_heading(gp_name, taluka_name, district_name, parent_gp_name=None) -> str:
    gp_name = gp_name or ""
    taluka_name = taluka_name or ""
    district_name = district_name or ""
    if parent_gp_name:
        return f"ग्रामपंचायत {parent_gp_name}, गट ग्रा.पं. {gp_name}, ता. {taluka_name}, जि. {district_name}"
    return f"ग्रा.पं. {gp_name}, ता. {taluka_name}, जि. {district_name}"


def _short_construction_name(name, max_len: int = 18) -> str:
    name = (name or "").strip()
    if len(name) <= max_len:
        return name
    return name[: max_len - 1].rstrip() + "…"


def build_area_lines(record: dict, decimals: int = 2, short_names: bool = True, include_type: bool = True) -> list:
    """एकूण क्षेत्रफळ / बांधकाम (प्रत्येकी एक ओळ) / खाली जागा च्या ओळी - कचरा sticker
    आणि नाव प्लेट दोन्ही हेच वापरतात, त्यामुळे कधीही एकमेकांपासून वेगळ्या दिसणार नाहीत.
    0 असलेल्या ओळी वगळतो. include_type=False केल्यास बांधकाम-प्रकाराचं नाव (कंसातलं)
    वगळतो - फक्त QR मजकूर आणखी लहान करण्यासाठी (इतर कुठेही वापरत नाही, तिथे
    include_type=True हाच राहतो)."""
    unit = record.get("areaUnit") or "sqft"
    construction_unit = record.get("constructionAreaUnit") or unit
    # क्षेत्रफळ MASTER "Round Up All Area" नुसार (Utility/area_display): चालू = वरचा पूर्ण
    # आकडा, बंद = अचूक (कमाल 2 दशांश, शेवटची शून्यं नाहीत). record मधले एकूण/खाली जागा
    # आकडे बॅकएंडने आधीच याच नियमाने केलेले असतात; areaRoundUp नसेल तर जसे आहेत तसे.
    # (decimals हा जुना पॅरामीटर आता वापरत नाही - सगळीकडे एकच नियम.)
    round_up = record.get("areaRoundUp")
    unit_lbl = _unit_label(unit)
    c_unit_lbl = _unit_label(construction_unit)

    east = record.get("areaEast") or 0
    west = record.get("areaWest") or 0
    north = record.get("areaNorth") or 0
    south = record.get("areaSouth") or 0
    avg_length = round((east + west) / 2, 2) if (east or west) else 0
    avg_width = round((north + south) / 2, 2) if (north or south) else 0
    total_area = record.get("totalareainmeters") if unit == "sqm" else record.get("total_arearinfoot")

    lines = []
    if total_area:
        total_area_fmt = area_text(total_area, round_up)
        if avg_length and avg_width:
            lines.append(f"एकूण क्षेत्रफळ : {fmt_side(avg_length)} X {fmt_side(avg_width)} = {total_area_fmt} {unit_lbl}")
        else:
            lines.append(f"एकूण क्षेत्रफळ : {total_area_fmt} {unit_lbl}")

    for c in (record.get("constructionType") or []):
        c_type_raw = (c.get("type") or "").strip()
        length = c.get("length") or 0
        width = c.get("width") or 0
        # बॅकएंडने नियमानुसार केलेलं बांधकाम क्षेत्रफळ (areaSqm/areaSqft) असल्यास तेच.
        area_key = "areaSqm" if construction_unit == "sqm" else "areaSqft"
        area = c.get(area_key) if c.get(area_key) not in (None, "") else round(length * width, 2)
        if not c_type_raw or c_type_raw.startswith("खाली जागा"):
            # खाली-जागा-प्रकारची construction रो "बांधकाम" म्हणून दाखवायची नाही - ती
            # जागा get_property_record मध्येच खाली जागाच्या एकूण बेरजेत आधी धरलेली
            # असते (खाली khaliJaga[0] मधून तेच वाचतो), इथे परत बेरीज करायची नाही
            # (दोनदा मोजली जाईल).
            continue
        if not area:
            continue
        area_fmt = area_text(area, round_up)
        if include_type:
            c_type = _short_construction_name(c_type_raw) if short_names else c_type_raw
            lines.append(f"बांधकाम : {fmt_side(length)} X {fmt_side(width)} = {area_fmt} {c_unit_lbl} ({c_type})")
        else:
            lines.append(f"बांधकाम : {fmt_side(length)} X {fmt_side(width)} = {area_fmt} {c_unit_lbl}")

    # खाली जागा - get_property_record आधीच (auto-computed उरलेलं + खाली-जागा-प्रकारच्या
    # construction रो चं क्षेत्रफळ) एकत्र करून totalkhalijagaareain* मध्ये देतो, तेच
    # थेट वापरतो.
    khali = record.get("khaliJaga") or []
    if khali:
        khali_area = khali[0].get("totalkhalijagaareainmeters") if unit == "sqm" else khali[0].get("totalkhalijagaareainfoot")
        khali_area = khali_area or 0.0
        if khali_area:
            khali_fmt = area_text(khali_area, round_up)
            lines.append(f"खाली जागा : {khali_fmt} {unit_lbl}")

    return lines


def _mobile_number(record: dict) -> str:
    """मोबाईल क्र. - रिकामा / फक्त शून्यं ("0", "००००") असेल तर "" """
    mobile = str(record.get("mobileNumber") or "").strip()
    if not mobile.translate(str.maketrans('०१२३४५६७८९', '0123456789')).strip("0 "):
        return ""
    return mobile


def build_contact_boundary_lines(record: dict) -> list:
    """मोबाईल क्र. आणि चतुःसीमा (दिशा: पूर्व/पश्चिम/उत्तर/दक्षिण) च्या ओळी - रिकाम्या वगळतो.
    नाव प्लेटवर ही माहिती छापत नाही, मोठ्या QR स्कॅन केल्यावरच दिसते (क्लायंट विनंती,
    नोव्हें 2026)."""
    lines = []
    mobile = _mobile_number(record)
    if mobile:
        lines.append(f"मोबाईल : {mobile}")
    for label, key in (("पूर्व", "boundaryEast"), ("पश्चिम", "boundaryWest"),
                       ("उत्तर", "boundaryNorth"), ("दक्षिण", "boundarySouth")):
        value = str(record.get(key) or "").strip()
        if value:
            lines.append(f"{label} : {value}")
    return lines


def build_construction_type_lines(record: dict) -> list:
    """प्रत्येक बांधकाम रो साठी "बांधकाम प्रकार : <प्रकार> (<मजला>)" ओळ - "खाली जागा"
    प्रकारच्या रो आणि रिकामा प्रकार वगळतो; मजला रिकामा असेल तर कंस नाही. नाव प्लेटवर
    छापत नाही, फक्त मोठ्या QR स्कॅन केल्यावर दिसते (क्लायंट, 19-नोव्हें 2026)."""
    lines = []
    for c in (record.get("constructionType") or []):
        c_type = (c.get("type") or "").strip()
        if not c_type or c_type.startswith("खाली जागा"):
            continue
        floor = str(c.get("floor") or "").strip()
        lines.append(f"बांधकाम प्रकार : {c_type} ({floor})" if floor else f"बांधकाम प्रकार : {c_type}")
    return lines


def build_property_qr_text(record: dict, parent_gp_name: str = None, year_label: str = None,
                           include_contact: bool = False) -> str:
    """record: get_property_record() / property_records_by_village() स्टाईलचा dict
    (srNo, propertyNumber, ownerName, occupantName, gramPanchayat, taluka, jilha,
    areaEast/West/North/South, total_arearinfoot, totalareainmeters, areaUnit,
    constructionAreaUnit, constructionType[], khaliJaga[], totalHouseTax,
    lightingTax, healthTax, sapanikar, vpanikar, cleaningTax, totaltax).

    Devanagari अक्षरं UTF-8 मध्ये प्रत्येकी ~3 बाईट्स घेतात, त्यामुळे मजकूर जरा जास्त
    लांब झाला तरी QR version खूप वाढतो (आणि छापलेल्या छोट्या बॉक्समध्ये स्कॅन करणं
    अवघड होतं) - म्हणून लेबल्स शक्य तितकी लहान ठेवतो, 0/रिकाम्या कराच्या ओळी (एकूण
    कर सोडून) वगळतो, बांधकाम-प्रकाराचं नाव (कंसातलं) वगळतो, आणि ग्रा.पं./ता./जि.
    मथळा ओळ वगळतो (ती कागदावर आधीच छापलेली असते - parent_gp_name इथे यामुळेच
    वापरत नाही, पण इतर कॉलर्सशी सुसंगत राहण्यासाठी parameter तसाच ठेवलाय).
    include_contact=True (फक्त नाव प्लेट): मोबाईल क्र. व चतुःसीमा ओळी, आणि बांधकाम
    ओळींनंतर प्रत्येक बांधकाम रो चा "बांधकाम प्रकार : <प्रकार> (<मजला>)" ओळ जोडतो."""
    lines = [
        f"अ.क्र. : {record.get('srNo') or ''}",
        f"मालमत्ता क्र. : {record.get('propertyNumber') or ''}",
    ]
    if QR_INCLUDE_OWNER_NAME:
        lines.append(f"मालक : {record.get('ownerName') or ''}")
    lines.append(f"भोगवटदार : {record.get('occupantName') or 'स्वतः'}")
    if include_contact:
        lines.extend(build_contact_boundary_lines(record))
    lines.extend(build_area_lines(record, include_type=False))
    if include_contact:
        lines.extend(build_construction_type_lines(record))
    if year_label:
        lines.append(f"साल : {year_label}")

    tax_items = [
        ("घरपट्टी", record.get("totalHouseTax")),
        ("दिवाबत्ती", record.get("lightingTax")),
        ("आरोग्य", record.get("healthTax")),
        ("सा.पाणी", record.get("sapanikar")),
        ("वि.पाणी", record.get("vpanikar")),
        ("सफाई", record.get("cleaningTax")),
    ]
    if include_contact:
        # नाव प्लेट: शौचालय कर (> 0 असल्यास) - ओळींची बेरीज = एकूण कर (क्लायंट, नोव्हें 2026)
        tax_items.append(("शौचालय कर", record.get("toiletTax")))
    for label, amount in tax_items:
        if _fmt_num(amount) != "0":
            lines.append(f"{label} : {_fmt_num(amount)}")
    lines.append(f"एकूण कर : {_fmt_num(record.get('totaltax'))}")

    return "\n".join(lines)


import re as _re

_QR_NAME_MAX = 25
_QR_NAME_SEP = _re.compile(r"\s*(?:,|/|\x00|\s\d+[\u200d\u200c]?\s*\)|\sव\s|\sand\s|\s(?=ई?इ?तर(?:[\s\d.]|$))|\s(?=(?:सौ|श्रीमती)(?:\.|\s)))\s*", _re.IGNORECASE)
_QR_NAME_ABBR = {"शे", "सौ", "श्री", "श्रीमती", "कै", "स्व", "डॉ", "डॉं", "मो", "कु", "चि", "ह", "भ", "प", "पं", "सै", "स"}
_QR_NAME_PREFIX = _re.compile(r"^((?:सौ|श्रीमती|श्री|कुमारी|कु)(?:\.\s*|\s+))")
_QR_NAME_OTHERS = _re.compile(r"^(?:व\s*)?ई?इ?तर\b")


def _visible_len(text):
    return len(text.replace("\u200d", "").replace("\u200c", ""))


def _qr_mark_dot_separators(name):
    """"." नावांमधला विभाजक असेल तर \x00 करतो. "शे.आझाद", "सौ.शोभा", "ह.भ.प." मधले "." (आधीचा शब्द
    ओळखीचं संक्षेप किंवा 2 अक्षरांपर्यंत) विभाजक नाहीत; " ." / " . " नेहमी विभाजक."""
    out = []
    for i, ch in enumerate(name):
        if ch != ".":
            out.append(ch)
            continue
        before = name[:i]
        if not before.strip():
            out.append(ch)
            continue
        if before.endswith(" "):
            out.append("\x00")
            continue
        word = _re.split(r"[\s.,/)\x00]", before)[-1]
        if word in _QR_NAME_ABBR or _visible_len(word) <= 2:
            out.append(ch)
        else:
            out.append("\x00")
    return "".join(out)


_QR_MAYAT = _re.compile(r"\(\s*मयत\s*\)|(?<!\S)मयत(?!\S)")


def _qr_first_last(person):
    """पहिल्या व्यक्तीचं नाव: फक्त पहिला शब्द + शेवटचा शब्द (आडनाव), मधली नावं वगळून (क्लायंट 7-डिसें 2026).
    "शे." / "सौ." / "शे" / "श्रीमती" सारखे उपसर्ग पुढच्या शब्दासोबतच राहतात; "(मयत)" / "मयत" असल्यास
    शेवटी तसंच. 2 (किंवा कमी) शब्द -> तसंच. मयत सोडून दुसरा कंस असेल (उदा. "(शिंदे)") -> नाव तसंच."""
    marks = _QR_MAYAT.findall(person)
    core = " ".join(_QR_MAYAT.sub(" ", person).split()).strip(" .")
    if not core or "(" in core or ")" in core:
        return person
    units, pend = [], ""
    for w in core.split(" "):
        stem = w.rstrip(".")
        if stem in _QR_NAME_ABBR and stem not in ("ह", "भ", "प", "स") or (w.endswith(".") and _visible_len(stem) <= 2):
            pend = (pend + " " + w).strip()   # उपसर्ग - पुढच्या शब्दाला चिकटवायचा
            continue
        units.append((pend + " " + w).strip() if pend else w)
        pend = ""
    if pend:
        units.append(pend)
    if len(units) > 2:
        core = units[0] + " " + units[-1]
    return " ".join([core] + [" ".join(m.split()) for m in marks])


def _qr_short_name(name):
    """रिपोर्टवरच्या मालमत्ता QR साठी मालक/भोगवटदार (क्लायंट, 7-डिसें 2026, short13):
    पहिली व्यक्ती -> पहिला शब्द + आडनाव (_qr_first_last; "(मयत)" राहतं, शे./सौ. शब्दासोबत, 2 शब्द तसेच).
    दुसरी व्यक्ती (नवरा + बायको, "." / ". " / ".सौ" / "," / "/" / "व" ने जोडलेले) -> ", " + उपसर्ग
    (सौ/सौ./श्रीमती असल्यास, जसा लिहिला तसा) + पहिलं नाव:
        "अरूण दिगांबर तंडे.सौ सखुबाई अरूण तंडे" -> "अरूण तंडे, सौ सखुबाई"
    तीन किंवा जास्त व्यक्ती -> फक्त पहिल्या दोघी, " इ." नाही; "इतर" -> ते शब्द वगळून.
    रिपोर्टवर छापलेलं नाव पूर्णच राहतं. (पूर्वी short4-short10: पहिलं नाव + " इ.")"""
    name = " ".join(str(name or "").split())
    if not name:
        return name
    body = _re.sub(r"^\d+[\u200d\u200c]?\s*\)\s*", "", name)
    # "(मयत)" / "मयत" नंतर आणखी नाव (उदा. "पानपट्टे (मयत) श्रीमती मनकर्णा") -> तिथे दुसरी व्यक्ती
    body = _re.sub(r"(\(\s*मयत\s*\)|(?<!\S)मयत)\s+(?=[^\s.,/])", r"\1, ", body)
    parts = [x.strip(" .") for x in _QR_NAME_SEP.split(_qr_mark_dot_separators(body))]
    parts = [x.replace("\x00", ".") for x in parts if x]
    persons = []
    for p in parts:
        if _QR_NAME_OTHERS.match(p):
            break
        # "काळे. (मयत)" / "सुरोशे.(मयत) श्रीमती ..." - मयत आधीच्या व्यक्तीचं
        m = _re.match(r"^(\(\s*मयत\s*\)|मयत(?!\S))\s*\.?\s*", p)
        if m and persons:
            persons[-1] += " " + m.group(1)
            p = p[m.end():].strip(" .")
            if not p:
                continue
        persons.append(p)
    if not persons:
        return name
    out = _qr_first_last(persons[0])
    if len(persons) >= 2:
        second = persons[1]
        m = _QR_NAME_PREFIX.match(second)
        prefix = m.group(1) if m else ""
        rest = second[len(prefix):].split(" ")
        out += ", " + prefix + (rest[0] if rest and rest[0] else "")
        out = out.rstrip(" .")
    return out


def _qr_owner_names(name):
    """मालमत्ता QR "मा.धा.ना." (क्लायंट 7-डिसें 2026, short14): पहिल्या व्यक्तीचं पूर्ण नाव (पहिलं+मधलं+आडनाव,
    "(मयत)" सह, जसं लिहिलं तसं) + " / " + दुसऱ्या व्यक्तीचा उपसर्ग (सौ/सौ./श्रीमती/श्री/कु असल्यास) + पहिलं नाव.
    एकच व्यक्ती -> फक्त पूर्ण नाव; 3+ -> फक्त पहिल्या दोघी. व्यक्ती वेगळ्या करण्याचे नियम _qr_short_name सारखेच.
        "अरूण दिगांबर तंडे.सौ सखुबाई अरूण तंडे" -> "अरूण दिगांबर तंडे / सौ सखुबाई" """
    name = " ".join(str(name or "").split())
    if not name:
        return name
    body = _re.sub(r"^\d+[‍‌]?\s*\)\s*", "", name)
    body = _re.sub(r"(\(\s*मयत\s*\)|(?<!\S)मयत)\s+(?=[^\s.,/])", r"\1, ", body)
    parts = [x.strip(" .") for x in _QR_NAME_SEP.split(_qr_mark_dot_separators(body))]
    parts = [x.replace("\x00", ".") for x in parts if x]
    persons = []
    for p in parts:
        if _QR_NAME_OTHERS.match(p):
            break
        m = _re.match(r"^(\(\s*मयत\s*\)|मयत(?!\S))\s*\.?\s*", p)
        if m and persons:
            persons[-1] += " " + m.group(1)
            p = p[m.end():].strip(" .")
            if not p:
                continue
        persons.append(p)
    if not persons:
        return name
    out = persons[0]
    if len(persons) >= 2:
        second = persons[1]
        m = _QR_NAME_PREFIX.match(second)
        prefix = m.group(1) if m else ""
        rest = second[len(prefix):].split(" ")
        first = rest[0] if rest and rest[0] else ""
        if prefix or first:
            out += " / " + (prefix + first).strip()
    return out.strip(" .")


def _qr_area_total_lines(record: dict, compact: bool = False) -> list:
    """मालमत्ता QR साठी फक्त बेरजा (क्लायंट, 3-डिसें 2026): "एकूण क्षेत्रफळ : 401.34 चौ.फु." आणि
    "बांधकाम : 646.00 चौ.फु." (अनेक बांधकाम रो असतील तर त्यांची बेरीज; खाली-जागा-प्रकारच्या रो वगळून -
    build_area_lines सारखंच). 2 दशांश (area_2dp_text). 0 असल्यास ओळ नाही."""
    from Utility.area_display import area_2dp_text
    unit = record.get("areaUnit") or "sqft"
    c_unit = record.get("constructionAreaUnit") or unit
    lines = []
    total_area = record.get("totalareainmeters") if unit == "sqm" else record.get("total_arearinfoot")
    try:
        total_area = float(total_area or 0)
    except (TypeError, ValueError):
        total_area = 0
    if total_area:
        lines.append(f"क्षेत्रफळ:{area_2dp_text(total_area)}" if compact
                     else f"एकूण क्षेत्रफळ : {area_2dp_text(total_area)} {_unit_label(unit)}")
    area_key = "areaSqm" if c_unit == "sqm" else "areaSqft"
    built = 0.0
    for c in (record.get("constructionType") or []):
        c_type = (c.get("type") or "").strip()
        if not c_type or c_type.startswith("खाली जागा"):
            continue
        a = c.get(area_key)
        if a in (None, ""):
            a = round((c.get("length") or 0) * (c.get("width") or 0), 2)
        try:
            built += float(a or 0)
        except (TypeError, ValueError):
            pass
    if built:
        lines.append(f"बांधकाम:{area_2dp_text(built)}" if compact
                     else f"बांधकाम : {area_2dp_text(built)} {_unit_label(c_unit)}")
    return lines


def _qr_sqft_whole(value) -> str:
    """चौ.फु. पूर्ण संख्या (half-up), 0 / रिकामं -> "" (क्लायंट, 4-डिसें 2026)."""
    from decimal import Decimal, ROUND_HALF_UP
    try:
        v = float(value or 0)
    except (TypeError, ValueError):
        return ""
    n = int(Decimal(repr(v)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    return str(n) if n else ""


def _qr_sqft_area_lines(record: dict) -> list:
    """मालमत्ता QR (short8): फक्त "क्षेत्रफळ:<एकूण चौ.फु.>" (short7 मधली "बांधकाम:" ओळ काढली) -
    नेहमी चौ.फु. (मालमत्तेचं एकक चौ.मी. असलं तरी), पूर्ण संख्या, एकक नाही. खाली-जागा-प्रकारच्या
    रो वगळतो (build_area_lines सारखंच). पूर्ण संख्या 0 झाल्यास ओळ नाही."""
    from Utility.area_units import to_sqft
    lines = []
    unit = record.get("areaUnit") or "sqft"
    total = record.get("total_arearinfoot")
    if total in (None, "", 0) and unit == "sqm":
        total = to_sqft(record.get("totalareainmeters"), "sqm")
    t = _qr_sqft_whole(total)
    if t:
        lines.append(f"क्षेत्रफळ:{t}")
    # बांधकाम ओळ काढली (क्लायंट 4-डिसें 2026, short8)
    return lines


def build_property_qr_text_short(record: dict, year_label: str = None) -> str:
    """रिपोर्ट्सवरचा "मालमत्ता QR" (नमुना-8 प्रिंट्स, 9क, 9क-2, लेख, लेख-2, पावती -
    /namuna8/property_qrcode व मालमत्ता सेव्ह/अपडेट). क्लायंट (7-डिसें 2026, short14) - जुन्या
    सॉफ्टवेअरसारख्या फक्त 4 ओळी (अ.क्र./भोगवटदार/घरपट्टी नाहीत):
        मा.धा.ना.: अरूण दिगांबर तंडे / सौ सखुबाई   (_qr_owner_names)
        मा.क्र.: 349
        एकूण क्षेत्रफळ: 401                         (चौ.फु., पूर्ण संख्या; 0 -> ओळ नाही)
        एकूण कर: 705
    9K2 / VP 9K2 (fmt=3) अ.क्र. URL मधल्या अनुक्रमांकावरून जोडतात (namuna8_apis._qr_text_3_lines).
    खालचं जुनं वर्णन (short8-short13) इतिहासासाठी. क्लायंट (4-डिसें 2026, short8): 7 ओळी, साल व बांधकाम नाहीत;
    क्षेत्रफळ चौ.फु. पूर्ण संख्या (_qr_sqft_area_lines). पूर्वी (3-डिसें 2026): 9 ओळी
    (रिकामी/0 ओळ वगळतो; एकूण कर नेहमी), दिवाबत्ती/आरोग्य/पाणी नाहीत. लहान लेबल्स, ":" भोवती
    जागा नाही, क्षेत्रफळ/बांधकाम एकक नाही (क्लायंट 3-डिसें 2026 - QR कमी दाट, कागदावर स्कॅन):
        अ.क्र.:8
        मा.क्र.:349
        मालक:<नाव>
        भोगवट:<भोगवटदार>
        (पहिली व्यक्ती पहिला शब्द + आडनाव, दुसरी "सौ <पहिलं नाव>" - _qr_short_name)
        क्षेत्रफळ:401          (चौ.फु., पूर्ण संख्या)
        घरपट्टी:520
        एकूण कर:705
    QR error correction L (क्लायंट 4-डिसें 2026; QRCodeGeneration.createQRcodeTextTemp / property_qrcode).
    year_label आता वापरत नाही (जुन्या कॉलर्ससाठी parameter तसाच).
    स्वरूप बदललं तर Utility/qr_cache.QR_TEXT_VERSION बदलायचा. नाव प्लेट QR वेगळा
    (build_property_qr_text, include_contact=True - पूर्ण मजकूर)."""
    lines = []
    owner = _qr_owner_names(record.get("ownerName")) or _qr_owner_names(record.get("occupantName"))
    if owner:
        lines.append(f"मा.धा.ना.: {owner}")
    pn = str(record.get("propertyNumber") or "").strip()
    if pn:
        lines.append(f"मा.क्र.: {pn}")
    area = _qr_sqft_area_lines(record)
    if area:
        lines.append("एकूण क्षेत्रफळ: " + area[0].split(":", 1)[1])
    lines.append(f"एकूण कर: {_fmt_num(record.get('totaltax'))}")
    return "\n".join(lines)
