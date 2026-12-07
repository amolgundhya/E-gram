"""नमुना-9 स्क्रीन टेबल - Excel (.xlsx) export.

स्क्रीनवरची यादी (/namuna9/table-data) जशीच्या तशी: तेच कॉलम, तोच क्रम, तीच सूत्रे
(एकूण घर = मागील + दंड + चालू, इतर एकूण = मागील + चालू, शेवटचा एकूण = सर्व एकूण + वारंट + नोटीस).
पासवर्ड इतर Excel exports प्रमाणेच (Namuna8SettingChecklist.exportPassword).
"""
import io
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

import database
from namuna8 import namuna8_model
from namuna9.namuna9_apis import get_table_data
from Yadi.ReportCreationUsingJinja.yadi_xlsx_export import workbook_to_bytes

router = APIRouter(prefix="/namuna9", tags=["namuna9"])

# (key, header, kind) - Namuna9.tsx च्या tableHeaders क्रमाने.
TAXES = [
    ("Ghar", "घर"),
    ("Diva", "दिवा"),
    ("AarogyaKar", "आ.कर."),
    ("Sapanikar", "सा.पाणी"),
    ("Vpanikar", "वि.पाणी"),
    ("CleaningTax", "सफाई"),
    ("ToiletTax", "शौचालय"),
]


def _columns():
    cols = [
        ("srNo", "अ. क्र.", "int"),
        ("malmattaKramank", "मा. क्र.", "text"),
        ("ownerName", "मा. धारकाचे नाव", "text"),
        ("occupantNames", "भोगवटदार", "text"),
    ]
    for key, label in TAXES:
        cols.append(("shakti" + key, "मागील " + label, "num"))
        if key == "Ghar":
            cols.append(("dand", "दंड", "num"))
        cols.append(("chalu" + key, "चालू " + label, "num"))
        cols.append(("ekun" + key, "एकूण " + label, "num"))
    cols += [
        ("warrantFee", "वारंट फी", "num"),
        ("noticeFee", "नोटीस फी", "num"),
        ("total", "एकूण", "num"),
    ]
    return cols


def _num(v):
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def _excel_row(row):
    """स्क्रीनवरच्या एका ओळीसारखी dict (computeEkunWithEdits / computeRowTotalWithEdits)."""
    out = {
        "srNo": row.get("srNo") if row.get("srNo") is not None else row.get("anukramk"),
        "malmattaKramank": "" if row.get("malmattaKramank") is None else str(row.get("malmattaKramank")),
        "ownerName": row.get("ownerNamesPlain") if row.get("ownerNamesPlain") is not None else (row.get("ownerNames") or ""),
        "occupantNames": row.get("occupantNames") or "",
    }
    total = 0.0
    for key, _ in TAXES:
        shakti = _num(row.get("shakti" + key))
        chalu = _num(row.get("chalu" + key))
        out["shakti" + key] = shakti
        out["chalu" + key] = chalu
        ekun = shakti + chalu
        if key == "Ghar":
            dand = _num(row.get("dand"))
            out["dand"] = dand
            ekun += dand
        out["ekun" + key] = ekun
        total += ekun
    out["warrantFee"] = _num(row.get("warrantFee"))
    out["noticeFee"] = _num(row.get("noticeFee"))
    out["total"] = total + out["warrantFee"] + out["noticeFee"]
    return out


@router.get("/export-xlsx")
def export_namuna9_xlsx(
    village_id: int = Query(...),
    year: str = Query(...),
    district_id: int = Query(None),
    taluka_id: int = Query(None),
    gram_panchayat_id: int = Query(None),
    applyWarrantFee: bool = Query(False),
    applyNoticeFee: bool = Query(False),
    applyPenalty: bool = Query(False),
    sortByName: bool = Query(False),
    db: Session = Depends(database.get_db),
):
    village = db.query(namuna8_model.Village).filter(namuna8_model.Village.id == village_id).first()
    if not village:
        raise HTTPException(status_code=404, detail="गाव सापडले नाही")
    district_id = district_id or village.district_id
    taluka_id = taluka_id or village.taluka_id
    gram_panchayat_id = gram_panchayat_id or village.gram_panchayat_id

    rows = get_table_data(
        villageId=village_id,
        yearslap=year,
        district_id=district_id,
        taluka_id=taluka_id,
        gram_panchayat_id=gram_panchayat_id,
        applyWarrantFee=applyWarrantFee,
        applyNoticeFee=applyNoticeFee,
        applyPenalty=applyPenalty,
        sortByName=sortByName,
        db=db,
    ) or []

    # Master मध्ये सेट केलेला export पासवर्ड (गाव पंचायतीनुसार) - इतर exports प्रमाणेच.
    password = None
    if gram_panchayat_id:
        checklist = db.query(namuna8_model.Namuna8SettingChecklist).filter(
            namuna8_model.Namuna8SettingChecklist.gram_panchayat_id == gram_panchayat_id
        ).first()
        if checklist and getattr(checklist, "exportPassword", None):
            password = checklist.exportPassword

    # openpyxl फक्त export वेळीच लोड (सर्व्हर स्टार्टअप जलद).
    from openpyxl import Workbook
    from openpyxl.styles import Font, Alignment
    from openpyxl.utils import get_column_letter

    cols = _columns()
    wb = Workbook()
    ws = wb.active
    ws.title = "नमुना 9"
    bold = Font(bold=True)
    head_align = Alignment(horizontal="center", vertical="center", wrap_text=True)
    num_fmt = "0.00"

    for c, (_, label, _) in enumerate(cols, start=1):
        cell = ws.cell(row=1, column=c, value=label)
        cell.font = bold
        cell.alignment = head_align

    sums = {}
    r = 1
    for raw in rows:
        r += 1
        data = _excel_row(raw)
        for c, (key, _, kind) in enumerate(cols, start=1):
            v = data.get(key)
            cell = ws.cell(row=r, column=c)
            if kind == "num":
                cell.value = round(v, 2)
                cell.number_format = num_fmt
                sums[key] = sums.get(key, 0.0) + v
            elif kind == "text":
                cell.value = "" if v is None else str(v)
                cell.number_format = "@"
            else:
                cell.value = v
    last_data_row = r

    # बेरीज ओळ (खाली)
    r += 1
    ws.cell(row=r, column=1, value="बेरीज").font = bold
    for c, (key, _, kind) in enumerate(cols, start=1):
        if kind == "num":
            cell = ws.cell(row=r, column=c, value=round(sums.get(key, 0.0), 2))
            cell.number_format = num_fmt
            cell.font = bold

    ws.freeze_panes = "A2"
    ws.auto_filter.ref = "A1:%s%d" % (get_column_letter(len(cols)), max(last_data_row, 1))
    for c, (key, label, kind) in enumerate(cols, start=1):
        width = 30 if key in ("ownerName", "occupantNames") else max(len(label) + 2, 11)
        ws.column_dimensions[get_column_letter(c)].width = width

    xlsx_bytes = workbook_to_bytes(wb, password=password)
    filename = "Namuna9_%s_%s.xlsx" % ((village.name or "").strip() or village_id, year)
    ascii_name = "Namuna9_%s_%s.xlsx" % (village_id, year)
    return StreamingResponse(
        io.BytesIO(xlsx_bytes),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": "attachment; filename=\"%s\"; filename*=UTF-8''%s" % (ascii_name, quote(filename)),
        },
    )
