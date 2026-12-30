from jinja2 import Environment, FileSystemLoader, Undefined, Template
from Utility.area_display import jinja_area, wrap_area_numbers, fmt_side
import os
import re
import requests
from datetime import datetime, date
from fastapi import APIRouter , Request
from fastapi.responses import JSONResponse
from Utility.QRcodeGeneration import QRCodeGeneration
from Utility.qr_text import build_property_qr_text, build_area_lines, build_gp_heading
from Utility import fast_qr
from Utility.benefit_year import financial_year_full, register_benefit_helpers
import httpx
from fastapi import FastAPI
from fastapi.responses import FileResponse
router = APIRouter()
# Load templates from the 'templates' folder (adjust path as needed)
# Init environment
base_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
template_dir = os.path.join(base_dir, 'templates')
namuna8_template_dir = os.path.join(template_dir ,'Namuna8' )
# static_dir = os.path.join(base_dir, 'reports')


class _AreaTemplate(Template):
    """सर्व नमुना-8 प्रिंट्स: context मधली क्षेत्रफळं (एकूण/बांधकाम/खाली जागा, चौ.फु./चौ.मी.,
    बांधकाम रो areaSqft/areaSqm) नेहमी 2 दशांशात छापली जावीत ("338.00") - |area न
    लावलेल्या जागीही (क्लायंट 22-Nov-2026). Utility.area_display.wrap_area_numbers."""
    def render(self, *args, **kwargs):
        return super().render(*[wrap_area_numbers(a) for a in args],
                              **{k: wrap_area_numbers(v) for k, v in kwargs.items()})


env = Environment(loader=FileSystemLoader(namuna8_template_dir))
env.template_class = _AreaTemplate

# शौचालय/घरकुल लाभ वर्ष - तारीख टाकली असली तरी प्रिंटमध्ये फक्त "2020-2021" (Utility/benefit_year.py)
env.filters['financial_year_full'] = financial_year_full
# शौचालय/घरकुल प्रिंट मजकूर - toilet_display()/gharkul_display() (Utility/benefit_year.py)
register_benefit_helpers(env)

# चौ.फु. क्षेत्रफळ/लांबी-रुंदी आकड्यांना 10.76 (किंवा 1/10.76) रूपांतरणामुळे 599.98,
# 1199.96 सारखे किंचित-चुकीचे आकडे येतात - अपेक्षित आकड्याच्या 0.05 च्या आत असल्यास पूर्ण
# आकड्यापर्यंत (round) नेतो, नाहीतर normal 2-दशांश round करतो.
def round_sqft(value):
    try:
        v = float(value)
    except (TypeError, ValueError):
        return value
    nearest_whole = round(v)
    if abs(v - nearest_whole) <= 0.05:
        return int(nearest_whole)
    return round(v, 2)

env.filters['round_sqft'] = round_sqft
# क्षेत्रफळ (एकूण/बांधकाम/खाली जागा, चौ.फु./चौ.मी.) - नेहमी 2 दशांश ("338.00") - round_sqft
# सारखा 0.05 जवळचा आकडा पूर्ण करत नाही. round_sqft फक्त लांबी/रुंदीसाठी.
env.filters['area'] = jinja_area
# लांबी/रुंदी/बाजू: 12.0 -> "12", 6.4 -> "6.40" ('length' नाव Jinja चं स्वतःचं आहे म्हणून 'side')
env.filters['side'] = fmt_side

# रिकामी (None) value प्रिंटवर "None" म्हणून दिसू नये - |default('') फक्त undefined
# साठी चालतो, None साठी नाही. finalize प्रत्येक {{ }} output वर लागतो.
def _blank_none(value):
    return '' if value is None else value

env.finalize = _blank_none

# लांबी x रुंदी (उदा. "40 x 30"). दोन्ही बाजू रिकाम्या/0 असल्यास '' (म्हणजे "None x None"
# किंवा नुसतं " x " छापलं जात नाही); एकच बाजू असल्यास दुसरी "-".
def _side_present(v):
    if v is None or isinstance(v, Undefined):
        return False
    if isinstance(v, str):
        v = v.strip()
        if not v:
            return False
    try:
        return float(v) != 0
    except (TypeError, ValueError):
        return True

def area_sides(a, b):
    has_a, has_b = _side_present(a), _side_present(b)
    if not has_a and not has_b:
        return ''
    return f"{fmt_side(a) if has_a else '-'} x {fmt_side(b) if has_b else '-'}"

def has_area(v):
    """एकूण क्षेत्रफळ 0/रिकामे नाही ना."""
    return _side_present(v)

env.globals['area_sides'] = area_sides
env.globals['has_area'] = has_area

# नमुना-8 रजिस्टर (हजारो मालमत्ता) चं HTML 10-30 MB होतं, त्यातला मोठा भाग फक्त टॅग्सच्या मधली
# टेम्प्लेट indentation/रिकाम्या ओळी आणि प्रत्येक पानावर पुन्हा पुन्हा येणारे तेच <style> blocks.
# - फक्त दोन टॅग्सच्या मधलं, पूर्ण whitespace असलेलं आणि ओळ-बदल असलेलं अंतर (">  \n   <") एका
#   newline मध्ये बदलतो. एक whitespace ठेवतो कारण दोन inline टॅग्समधला space दिसतो; newline
#   ब्राउझरमध्ये त्याच एका space सारखाच दिसतो.
# - मजकुरातले (नावं, पत्ते, लेबल) spaces कधीच बदलत नाही; <pre>/<textarea>/<script>/<style> आतलं
#   काहीच बदलत नाही.
# - अगदी तसाच (byte-to-byte) <style> block दुसऱ्यांदा आला तर काढतो - तो काहीच बदलत नाही.
_STYLE_BLOCK_RE = re.compile(r'<style\b[^>]*>.*?</style>', re.S | re.I)
_RAW_BLOCK_RE = re.compile(r'(<(pre|textarea|script|style)\b[^>]*>.*?</\2\s*>)', re.S | re.I)
_BETWEEN_TAGS_WS_RE = re.compile(r'>[ \t\r]*\n[ \t\r\n]*<')

def compact_register_html(html):
    seen = set()

    def _first_style_only(m):
        block = m.group(0)
        if block in seen:
            return ''
        seen.add(block)
        return block

    html = _STYLE_BLOCK_RE.sub(_first_style_only, html)
    parts = _RAW_BLOCK_RE.split(html)
    out = []
    # split: [बाहेरचा मजकूर, raw block, टॅगचं नाव, बाहेरचा मजकूर, ...]
    for i in range(0, len(parts), 3):
        out.append(_BETWEEN_TAGS_WS_RE.sub('>\n<', parts[i]))
        if i + 1 < len(parts):
            out.append(parts[i + 1])
    return ''.join(out)

# # Get the user home directory
home_path = os.path.expanduser("~")
logs_path = os.path.expanduser("~")
logs_dir = os.path.join(logs_path, "logs")   # Create logs folder inside home
os.makedirs(logs_dir, exist_ok=True)

file_path = os.path.join(logs_dir, "logs.txt")  # Log file path

# Path to: C:\Users\<User>\AppData\Local\grampanchayat\reports
static_dir = os.path.join(home_path, 'Documents', 'grampanchayat', 'reports')

# Create the full directory path if it doesn't exist
# os.makedirs(reports_path, exist_ok=True)  

# print("Reports folder created at:", reports_path)

# API base URL
localhost = "http://127.0.0.1:8000"


# @router.get("/reports/output.html")
# def serve_output_html():
#     home_path = os.path.expanduser("~")
#     file_path = os.path.join(home_path, 'Documents', 'grampanchayat', 'reports')
#     print('file_path ---->' , file_path)
#     if os.path.exists(file_path):
#         return FileResponse(file_path, media_type="text/html")
#     return {"error": "File not found"}


@router.post('/prakar1')
async def prakar1(request : Request):
    try:
        # Load template
        requestData = await request.json()
        villageId = requestData.get("villageID")
        district_id = requestData.get("district_id")
        taluka_id = requestData.get("taluka_id")
        gram_panchayat_id = requestData.get("gram_panchayat_id")
        
        checkbox = requestData.get("checkbox")

        # Call API - use base URL from request to avoid localhost issues in installer
        base_url = str(request.base_url).rstrip('/')
        if checkbox:
            template = env.get_template('namuna8Prakar1.html')
            async with httpx.AsyncClient() as client:
                response = await client.get(
                    f'{base_url}/namuna8/recordresponses/property_records_by_gram_panchayat/1',
                    params={"district_id": district_id, "taluka_id": taluka_id},
                    timeout=300.0
                )
            if response.status_code != 200:
                raise Exception(f"API error {response.status_code}: {response.text}")
            response = response.json()
            data = []

            for village_name , records in response.items():
                data.append({
                    "villageName" : village_name,
                    "records" : records
                })

            if not isinstance(data, list):
                data = [data]    
        else:
            template = env.get_template('namuna8Prakar1.html')
            async with httpx.AsyncClient() as client:
                response = await client.get(f'{base_url}/namuna8/recordresponses/property_records_by_village/{villageId}' ,
                params={"district_id" : district_id , "taluka_id" : taluka_id , "gram_panchayat_id" : gram_panchayat_id}, timeout=300.0
            )
            if response.status_code != 200:
                raise Exception(f"API error {response.status_code}: {response.text}")

            data = response.json()
            if not isinstance(data, list):
                data = [data]

        if not data:
            return JSONResponse(
                status_code=404,
                content={
                    "success": False,
                    "message": "No records found for the given villageID.",
                    "data": {}
                }
            )
        # घर कर / पाणी कर Bank Scanner - only fetched/shown if the GP has turned
        # this on in Master settings.
        showBankScanner = False
        houseTaxQrUrl = None
        waterTaxQrUrl = None
        if gram_panchayat_id:
            try:
                async with httpx.AsyncClient() as client:
                    gp_resp = await client.get(f'{base_url}/location/gram-panchayats/{gram_panchayat_id}')
                if gp_resp.status_code == 200:
                    gp_data = gp_resp.json()
                    showBankScanner = bool(gp_data.get('show_bank_scanner_in_reports'))
                    if gp_data.get('house_tax_qr_url'):
                        houseTaxQrUrl = f'{base_url}/location/gram-panchayats/{gram_panchayat_id}/qr/house'
                    if gp_data.get('water_tax_qr_url'):
                        waterTaxQrUrl = f'{base_url}/location/gram-panchayats/{gram_panchayat_id}/qr/water'
            except Exception:
                pass
        # Extract top-level fields from the first record
        context = {
            'data': data,
            'gramPanchayat': data[0].get('gramPanchayat', ''),
            'village': data[0].get('village', ''),
            'taluka': data[0].get('taluka', ''),
            'jilha': data[0].get('jilha', ''),
            'yearFrom': data[0].get('yearFrom', ''),
            'yearTo': data[0].get('yearTo', ''),
            "tip" : data[0].get("tip" , ""),
            "pageNumber" : data[0].get("pageNumber" , ""),
            "showBankScanner": showBankScanner,
            "houseTaxQrUrl": houseTaxQrUrl,
            "waterTaxQrUrl": waterTaxQrUrl,
        }
        rendered_html = compact_register_html(template.render(**context))

        # Save output.html
        os.makedirs(static_dir, exist_ok=True)
        output_path = os.path.join(static_dir, 'output.html')
        with open(output_path, 'w', encoding='utf-8') as f:
            f.write(rendered_html)

        return JSONResponse(
            status_code=200,
            content={
                "success": True,
                "message": "Output file is created",
                "data": {}
            }
        )

    except Exception as e:
        return JSONResponse(
            status_code=500,
            content={
                "success": False,
                "message": f"Error: {str(e)}",
                "data": {}
            }
        )
        
@router.post('/prakar2')
async def prakar1(request : Request):
    try:
        # Load template
        requestData = await request.json()
        villageId = requestData.get("villageID")
        district_id = requestData.get("district_id")
        taluka_id = requestData.get("taluka_id")
        gram_panchayat_id = requestData.get("gram_panchayat_id")
        checkbox = requestData.get("checkbox")

        # Call API - use base URL from request to avoid localhost issues in installer
        base_url = str(request.base_url).rstrip('/')
        if checkbox:
            template = env.get_template('namuna8Prakar2.html')
            async with httpx.AsyncClient() as client:
                response = await client.get(f'{base_url}/namuna8/recordresponses/property_records_by_gram_panchayat/1' ,
                params={"district_id" : district_id , "taluka_id" : taluka_id},timeout=300.0
            )
            if response.status_code != 200:
                raise Exception(f"API error {response.status_code}: {response.text}")

            response = response.json()
            data = []

            for village_name , records in response.items():
                data.append({
                    "villageName" : village_name,
                    "records" : records
                })

            if not isinstance(data, list):
                data = [data]    
        else:
            template = env.get_template('namuna8Prakar2.html')
            async with httpx.AsyncClient() as client:
                response = await client.get(
                    f'{base_url}/namuna8/recordresponses/property_records_by_village/{villageId}',
                    params={"district_id": district_id, "taluka_id": taluka_id, "gram_panchayat_id": gram_panchayat_id},
                    timeout=300.0
                )
            if response.status_code != 200:
                raise Exception(f"API error {response.status_code}: {response.text}")

            data = response.json()
            if not isinstance(data, list):
                data = [data]

        if not data:
            return JSONResponse(
                status_code=404,
                content={
                    "success": False,
                    "message": "No records found for the given villageID.",
                    "data": {}
                }
            )

        # घर कर / पाणी कर Bank Scanner - only fetched/shown if the GP has turned
        # this on in Master settings.
        showBankScanner = False
        houseTaxQrUrl = None
        waterTaxQrUrl = None
        if gram_panchayat_id:
            try:
                async with httpx.AsyncClient() as client:
                    gp_resp = await client.get(f'{base_url}/location/gram-panchayats/{gram_panchayat_id}')
                if gp_resp.status_code == 200:
                    gp_data = gp_resp.json()
                    showBankScanner = bool(gp_data.get('show_bank_scanner_in_reports'))
                    if gp_data.get('house_tax_qr_url'):
                        houseTaxQrUrl = f'{base_url}/location/gram-panchayats/{gram_panchayat_id}/qr/house'
                    if gp_data.get('water_tax_qr_url'):
                        waterTaxQrUrl = f'{base_url}/location/gram-panchayats/{gram_panchayat_id}/qr/water'
            except Exception:
                pass

        # Render template
        if not isinstance(data, list):
            data = [data]
        # Extract top-level fields from the first record
        context = {
            'data': data,
            'gramPanchayat': data[0].get('gramPanchayat', ''),
            'village': data[0].get('village', ''),
            'taluka': data[0].get('taluka', ''),
            'jilha': data[0].get('jilha', ''),
            'yearFrom': data[0].get('yearFrom', ''),
            'yearTo': data[0].get('yearTo', ''),
            "tip" : data[0].get("tip" , ""),
            "pageNumber" : data[0].get("pageNumber" , ""),
            "showBankScanner": showBankScanner,
            "houseTaxQrUrl": houseTaxQrUrl,
            "waterTaxQrUrl": waterTaxQrUrl,
        }
        rendered_html = compact_register_html(template.render(**context))

        # Save output.html
        os.makedirs(static_dir, exist_ok=True)
        output_path = os.path.join(static_dir, 'output.html')
        with open(output_path, 'w', encoding='utf-8') as f:
            f.write(rendered_html)

        return JSONResponse(
            status_code=200,
            content={
                "success": True,
                "message": "Output file is created",
                "data": {}
            }
        )

    except Exception as e:
        return JSONResponse(
            status_code=500,
            content={
                "success": False,
                "message": f"Error: {str(e)}",
                "data": {}
            }
        )

@router.post('/prakar3')
async def prakar1(request : Request):
    try:
        # Load template
        requestData = await request.json()
        villageId = requestData.get("villageID")
        district_id = requestData.get("district_id")
        taluka_id = requestData.get("taluka_id")
        gram_panchayat_id = requestData.get("gram_panchayat_id")
        checkbox = requestData.get("checkbox")

        # Call API - use base URL from request to avoid localhost issues in installer
        base_url = str(request.base_url).rstrip('/')

        if checkbox:
            template = env.get_template('namuna8Prakar3.html')
            async with httpx.AsyncClient() as client:
                response = await client.get(f'{base_url}/namuna8/recordresponses/property_records_by_gram_panchayat/1' ,
                params={"district_id" : district_id , "taluka_id" : taluka_id},timeout=300.0
            )
            if response.status_code != 200:
                raise Exception(f"API error {response.status_code}: {response.text}")
            
            response = response.json()
            data = []

            for village_name , records in response.items():
                data.append({
                    "villageName" : village_name,
                    "records" : records
                })

            if not isinstance(data, list):
                data = [data]  
        else:
            template = env.get_template('namuna8Prakar3.html')
            async with httpx.AsyncClient() as client:
                response = await client.get(f'{base_url}/namuna8/recordresponses/property_records_by_village/{villageId}' ,
                params={"district_id" : district_id , "taluka_id" : taluka_id , "gram_panchayat_id" : gram_panchayat_id},
                timeout=300.0)
            if response.status_code != 200:
                raise Exception(f"API error {response.status_code}: {response.text}")

            data = response.json()
            if not isinstance(data, list):
                data = [data]  

        if not data:
            return JSONResponse(
                status_code=404,
                content={
                    "success": False,
                    "message": "No records found for the given villageID.",
                    "data": {}
                }
            )

        # घर कर / पाणी कर Bank Scanner - only fetched/shown if the GP has turned
        # this on in Master settings.
        showBankScanner = False
        houseTaxQrUrl = None
        waterTaxQrUrl = None
        if gram_panchayat_id:
            try:
                async with httpx.AsyncClient() as client:
                    gp_resp = await client.get(f'{base_url}/location/gram-panchayats/{gram_panchayat_id}')
                if gp_resp.status_code == 200:
                    gp_data = gp_resp.json()
                    showBankScanner = bool(gp_data.get('show_bank_scanner_in_reports'))
                    if gp_data.get('house_tax_qr_url'):
                        houseTaxQrUrl = f'{base_url}/location/gram-panchayats/{gram_panchayat_id}/qr/house'
                    if gp_data.get('water_tax_qr_url'):
                        waterTaxQrUrl = f'{base_url}/location/gram-panchayats/{gram_panchayat_id}/qr/water'
            except Exception:
                pass

        # Render template
        if not isinstance(data, list):
            data = [data]
        # Extract top-level fields from the first record
        context = {
            'data': data,
            'gramPanchayat': data[0].get('gramPanchayat', ''),
            'village': data[0].get('village', ''),
            'taluka': data[0].get('taluka', ''),
            'jilha': data[0].get('jilha', ''),
            'yearFrom': data[0].get('yearFrom', ''),
            'yearTo': data[0].get('yearTo', ''),
            "tip" : data[0].get("tip" , ""),
            "pageNumber" : data[0].get("pageNumber" , ""),
            "showBankScanner": showBankScanner,
            "houseTaxQrUrl": houseTaxQrUrl,
            "waterTaxQrUrl": waterTaxQrUrl,
        }
        rendered_html = compact_register_html(template.render(**context))
        
        # Save output.html
        os.makedirs(static_dir, exist_ok=True)
        output_path = os.path.join(static_dir, 'output.html')
        with open(output_path, 'w', encoding='utf-8') as f:
            f.write(rendered_html)

        return JSONResponse(
            status_code=200,
            content={
                "success": True,
                "message": "Output file is created",
                "data": {}
            }
        )

    except Exception as e:
        return JSONResponse(
            status_code=500,
            content={
                "success": False,
                "message": f"Error: {str(e)}",
                "data": {}
            }
        )
        
@router.post('/prakar4bhag1')
async def prakar1(request : Request):
    try:
        # Load template
        requestData = await request.json()
        villageId = requestData.get("villageID")
        district_id = requestData.get("district_id")
        taluka_id = requestData.get("taluka_id")
        gram_panchayat_id = requestData.get("gram_panchayat_id")
        checkbox = requestData.get("checkbox")
        # Call API - use base URL from request to avoid localhost issues in installer
        base_url = str(request.base_url).rstrip('/')
        if checkbox:
            template = env.get_template('namuna8Prakar4bhag1copy.html')
            async with httpx.AsyncClient() as client:
                response = await client.get(f'{base_url}/namuna8/recordresponses/property_records_by_gram_panchayat/1' ,
                params={"district_id" : district_id , "taluka_id" : taluka_id},
                timeout=300.0
            )
            if response.status_code != 200:
                raise Exception(f"API error {response.status_code}: {response.text}")
            
            response = response.json()
            data = []

            for village_name , records in response.items():
                data.append({
                    "villageName" : village_name,
                    "records" : records
                })

            if not isinstance(data, list):
                data = [data]  

        else:
            template = env.get_template('namuna8Prakar4bhag1.html')
            async with httpx.AsyncClient() as client:
                response = await client.get(f'{base_url}/namuna8/recordresponses/property_records_by_village/{villageId}' ,
                params={"district_id" : district_id , "taluka_id" : taluka_id , "gram_panchayat_id" : gram_panchayat_id},timeout=300.0)
            if response.status_code != 200:
                raise Exception(f"API error {response.status_code}: {response.text}")

            data = response.json()
            if not isinstance(data, list):
                data = [data]  

        if not data:
            return JSONResponse(
                status_code=404,
                content={
                    "success": False,
                    "message": "No records found for the given villageID.",
                    "data": {}
                }
            )

        # घर कर / पाणी कर Bank Scanner - only fetched/shown if the GP has turned
        # this on in Master settings.
        showBankScanner = False
        houseTaxQrUrl = None
        waterTaxQrUrl = None
        if gram_panchayat_id:
            try:
                async with httpx.AsyncClient() as client:
                    gp_resp = await client.get(f'{base_url}/location/gram-panchayats/{gram_panchayat_id}')
                if gp_resp.status_code == 200:
                    gp_data = gp_resp.json()
                    showBankScanner = bool(gp_data.get('show_bank_scanner_in_reports'))
                    if gp_data.get('house_tax_qr_url'):
                        houseTaxQrUrl = f'{base_url}/location/gram-panchayats/{gram_panchayat_id}/qr/house'
                    if gp_data.get('water_tax_qr_url'):
                        waterTaxQrUrl = f'{base_url}/location/gram-panchayats/{gram_panchayat_id}/qr/water'
            except Exception:
                pass

        # Render template
        if not isinstance(data, list):
            data = [data]
        # Extract top-level fields from the first record
        context = {
            'data': data,
            'gramPanchayat': data[0].get('gramPanchayat', ''),
            'village': data[0].get('village', ''),
            'taluka': data[0].get('taluka', ''),
            'jilha': data[0].get('jilha', ''),
            'yearFrom': data[0].get('yearFrom', ''),
            'yearTo': data[0].get('yearTo', ''),
            "tip" : data[0].get("tip" , ""),
            "pageNumber" : data[0].get("pageNumber" , ""),
            "showBankScanner": showBankScanner,
            "houseTaxQrUrl": houseTaxQrUrl,
            "waterTaxQrUrl": waterTaxQrUrl,
        }
        rendered_html = compact_register_html(template.render(**context))
        
        # Save output.html
        os.makedirs(static_dir, exist_ok=True)
        output_path = os.path.join(static_dir, 'output.html')
        with open(output_path, 'w', encoding='utf-8') as f:
            f.write(rendered_html)

        return JSONResponse(
            status_code=200,
            content={
                "success": True,
                "message": "Output file is created",
                "data": {}
            }
        )

    except Exception as e:
        return JSONResponse(
            status_code=500,
            content={
                "success": False,
                "message": f"Error: {str(e)}",
                "data": {}
            }
        )
        
@router.post('/prakar4bhag2')
async def prakar1(request : Request):
    try:
        # Load template
        requestData = await request.json()
        villageId = requestData.get("villageID")
        district_id = requestData.get("district_id")
        taluka_id = requestData.get("taluka_id")
        gram_panchayat_id = requestData.get("gram_panchayat_id")
        
        checkbox = requestData.get("checkbox")
        # Call API - use base URL from request to avoid localhost issues in installer
        base_url = str(request.base_url).rstrip('/')
        if checkbox:
            template = env.get_template('namuna8Prakar4bhag2copy.html')
            async with httpx.AsyncClient() as client:
                response = await client.get(f'{base_url}/namuna8/recordresponses/property_records_by_gram_panchayat/1' ,
                params={"district_id" : district_id , "taluka_id" : taluka_id}, timeout=300.0
            )
            if response.status_code != 200:
                raise Exception(f"API error {response.status_code}: {response.text}")
            
            response = response.json()
            data = []

            for village_name , records in response.items():
                data.append({
                    "villageName" : village_name,
                    "records" : records
                })

            if not isinstance(data, list):
                data = [data]  
        else:
            template = env.get_template('namuna8Prakar4bhag2.html')
            async with httpx.AsyncClient() as client:
                response = await client.get(f'{base_url}/namuna8/recordresponses/property_records_by_village/{villageId}' ,
                params={"district_id" : district_id , "taluka_id" : taluka_id , "gram_panchayat_id" : gram_panchayat_id},timeout=300.0)
            if response.status_code != 200:
                raise Exception(f"API error {response.status_code}: {response.text}")

            data = response.json()
            if not isinstance(data, list):
                data = [data]  

        if not data:
            return JSONResponse(
                status_code=404,
                content={
                    "success": False,
                    "message": "No records found for the given villageID.",
                    "data": {}
                }
            )

        # घर कर / पाणी कर Bank Scanner - only fetched/shown if the GP has turned
        # this on in Master settings.
        showBankScanner = False
        houseTaxQrUrl = None
        waterTaxQrUrl = None
        if gram_panchayat_id:
            try:
                async with httpx.AsyncClient() as client:
                    gp_resp = await client.get(f'{base_url}/location/gram-panchayats/{gram_panchayat_id}')
                if gp_resp.status_code == 200:
                    gp_data = gp_resp.json()
                    showBankScanner = bool(gp_data.get('show_bank_scanner_in_reports'))
                    if gp_data.get('house_tax_qr_url'):
                        houseTaxQrUrl = f'{base_url}/location/gram-panchayats/{gram_panchayat_id}/qr/house'
                    if gp_data.get('water_tax_qr_url'):
                        waterTaxQrUrl = f'{base_url}/location/gram-panchayats/{gram_panchayat_id}/qr/water'
            except Exception:
                pass

        # Render template
        if not isinstance(data, list):
            data = [data]
        # Extract top-level fields from the first record
        context = {
            'data': data,
            'gramPanchayat': data[0].get('gramPanchayat', ''),
            'village': data[0].get('village', ''),
            'taluka': data[0].get('taluka', ''),
            'jilha': data[0].get('jilha', ''),
            'yearFrom': data[0].get('yearFrom', ''),
            'yearTo': data[0].get('yearTo', ''),
            "tip" : data[0].get("tip" , ""),
            "pageNumber" : data[0].get("pageNumber" , ""),
            "showBankScanner": showBankScanner,
            "houseTaxQrUrl": houseTaxQrUrl,
            "waterTaxQrUrl": waterTaxQrUrl,
        }
        rendered_html = compact_register_html(template.render(**context))
        
        # Save output.html
        os.makedirs(static_dir, exist_ok=True)
        output_path = os.path.join(static_dir, 'output.html')
        with open(output_path, 'w', encoding='utf-8') as f:
            f.write(rendered_html)

        return JSONResponse(
            status_code=200,
            content={
                "success": True,
                "message": "Output file is created",
                "data": {}
            }
        )

    except Exception as e:
        return JSONResponse(
            status_code=500,
            content={
                "success": False,
                "message": f"Error: {str(e)}",
                "data": {}
            }
        )

@router.post('/prakar5bhag1')
async def prakar1(request : Request):
    try:
        # Load template
        requestData = await request.json()
        villageId = requestData.get("villageID")
        district_id = requestData.get("district_id")
        taluka_id = requestData.get("taluka_id")
        gram_panchayat_id = requestData.get("gram_panchayat_id")
        
        checkbox = requestData.get("checkbox")

        # Call API - use base URL from request to avoid localhost issues in installer
        base_url = str(request.base_url).rstrip('/')
        if checkbox:
            template = env.get_template('namuna8Prakar5bhag1copy.html')
            async with httpx.AsyncClient() as client:
                response = await client.get(f'{base_url}/namuna8/recordresponses/property_records_by_gram_panchayat/1' ,
                params={"district_id" : district_id , "taluka_id" : taluka_id},
                timeout=300.0
            )
            if response.status_code != 200:
                raise Exception(f"API error {response.status_code}: {response.text}")

            response = response.json()
            data = []

            for village_name , records in response.items():
                data.append({
                    "villageName" : village_name,
                    "records" : records
                })

            if not isinstance(data, list):
                data = [data]  
        else:
            template = env.get_template('namuna8Prakar5bhag1.html')
            async with httpx.AsyncClient() as client:
                response = await client.get(f'{base_url}/namuna8/recordresponses/property_records_by_village/{villageId}' ,
                params={"district_id" : district_id , "taluka_id" : taluka_id , "gram_panchayat_id" : gram_panchayat_id},
                timeout=300.0)
            if response.status_code != 200:
                raise Exception(f"API error {response.status_code}: {response.text}")

            data = response.json()
            if not isinstance(data, list):
                data = [data]                                                

        if not data:
            return JSONResponse(
                status_code=404,
                content={
                    "success": False,
                    "message": "No records found for the given villageID.",
                    "data": {}
                }
            )

        # घर कर / पाणी कर Bank Scanner - only fetched/shown if the GP has turned
        # this on in Master settings.
        showBankScanner = False
        houseTaxQrUrl = None
        waterTaxQrUrl = None
        if gram_panchayat_id:
            try:
                async with httpx.AsyncClient() as client:
                    gp_resp = await client.get(f'{base_url}/location/gram-panchayats/{gram_panchayat_id}')
                if gp_resp.status_code == 200:
                    gp_data = gp_resp.json()
                    showBankScanner = bool(gp_data.get('show_bank_scanner_in_reports'))
                    if gp_data.get('house_tax_qr_url'):
                        houseTaxQrUrl = f'{base_url}/location/gram-panchayats/{gram_panchayat_id}/qr/house'
                    if gp_data.get('water_tax_qr_url'):
                        waterTaxQrUrl = f'{base_url}/location/gram-panchayats/{gram_panchayat_id}/qr/water'
            except Exception:
                pass

        # Render template
        if not isinstance(data, list):
            data = [data]
        # Extract top-level fields from the first record
        context = {
            'data': data,
            'gramPanchayat': data[0].get('gramPanchayat', ''),
            'village': data[0].get('village', ''),
            'taluka': data[0].get('taluka', ''),
            'jilha': data[0].get('jilha', ''),
            'yearFrom': data[0].get('yearFrom', ''),
            'yearTo': data[0].get('yearTo', ''),
            "tip" : data[0].get("tip" , ""),
            "pageNumber" : data[0].get("pageNumber" , ""),
            "showBankScanner": showBankScanner,
            "houseTaxQrUrl": houseTaxQrUrl,
            "waterTaxQrUrl": waterTaxQrUrl,
        }
        rendered_html = compact_register_html(template.render(**context))
        
        # Save output.html
        os.makedirs(static_dir, exist_ok=True)
        output_path = os.path.join(static_dir, 'output.html')
        with open(output_path, 'w', encoding='utf-8') as f:
            f.write(rendered_html)

        return JSONResponse(
            status_code=200,
            content={
                "success": True,
                "message": "Output file is created",
                "data": {}
            }
        )

    except Exception as e:
        return JSONResponse(
            status_code=500,
            content={
                "success": False,
                "message": f"Error: {str(e)}",
                "data": {}
            }
        )
        
@router.post('/prakar5bhag2')
async def prakar1(request : Request):
    try:
        # Load template
        requestData = await request.json()
        villageId = requestData.get("villageID")
        district_id = requestData.get("district_id")
        taluka_id = requestData.get("taluka_id")
        gram_panchayat_id = requestData.get("gram_panchayat_id")
        
        checkbox = requestData.get("checkbox")

        # Call API - use base URL from request to avoid localhost issues in installer
        base_url = str(request.base_url).rstrip('/')
        if checkbox:
            template = env.get_template('namuna8Prakar5bhag2copy.html')
            async with httpx.AsyncClient() as client:
                response = await client.get(f'{base_url}/namuna8/recordresponses/property_records_by_gram_panchayat/1' ,
                params={"district_id" : district_id , "taluka_id" : taluka_id},
                timeout=300.0
            )
            if response.status_code != 200:
                raise Exception(f"API error {response.status_code}: {response.text}")

            response = response.json()
            data = []

            for village_name , records in response.items():
                data.append({
                    "villageName" : village_name,
                    "records" : records
                })

            if not isinstance(data, list):
                data = [data]  
        else:
            template = env.get_template('namuna8Prakar5bhag2.html')
            async with httpx.AsyncClient() as client:
                response = await client.get(f'{base_url}/namuna8/recordresponses/property_records_by_village/{villageId}' ,
                params={"district_id" : district_id , "taluka_id" : taluka_id , "gram_panchayat_id" : gram_panchayat_id},timeout=300.0)
            if response.status_code != 200:
                raise Exception(f"API error {response.status_code}: {response.text}")

            data = response.json()
            if not isinstance(data, list):
                data = [data]  

        if not data:
            return JSONResponse(
                status_code=404,
                content={
                    "success": False,
                    "message": "No records found for the given villageID.",
                    "data": {}
                }
            )

        # घर कर / पाणी कर Bank Scanner - only fetched/shown if the GP has turned
        # this on in Master settings.
        showBankScanner = False
        houseTaxQrUrl = None
        waterTaxQrUrl = None
        if gram_panchayat_id:
            try:
                async with httpx.AsyncClient() as client:
                    gp_resp = await client.get(f'{base_url}/location/gram-panchayats/{gram_panchayat_id}')
                if gp_resp.status_code == 200:
                    gp_data = gp_resp.json()
                    showBankScanner = bool(gp_data.get('show_bank_scanner_in_reports'))
                    if gp_data.get('house_tax_qr_url'):
                        houseTaxQrUrl = f'{base_url}/location/gram-panchayats/{gram_panchayat_id}/qr/house'
                    if gp_data.get('water_tax_qr_url'):
                        waterTaxQrUrl = f'{base_url}/location/gram-panchayats/{gram_panchayat_id}/qr/water'
            except Exception:
                pass

        # Render template
        if not isinstance(data, list):
            data = [data]
        # Extract top-level fields from the first record
        context = {
            'data': data,
            'gramPanchayat': data[0].get('gramPanchayat', ''),
            'village': data[0].get('village', ''),
            'taluka': data[0].get('taluka', ''),
            'jilha': data[0].get('jilha', ''),
            'yearFrom': data[0].get('yearFrom', ''),
            'yearTo': data[0].get('yearTo', ''),
            "tip" : data[0].get("tip" , ""),
            "pageNumber" : data[0].get("pageNumber" , ""),
            "showBankScanner": showBankScanner,
            "houseTaxQrUrl": houseTaxQrUrl,
            "waterTaxQrUrl": waterTaxQrUrl,
        }
        rendered_html = compact_register_html(template.render(**context))
        
        # Save output.html
        os.makedirs(static_dir, exist_ok=True)
        output_path = os.path.join(static_dir, 'output.html')
        with open(output_path, 'w', encoding='utf-8') as f:
            f.write(rendered_html)

        return JSONResponse(
            status_code=200,
            content={
                "success": True,
                "message": "Output file is created",
                "data": {}
            }
        )

    except Exception as e:
        return JSONResponse(
            status_code=500,
            content={
                "success": False,
                "message": f"Error: {str(e)}",
                "data": {}
            }
        )

@router.post('/prakar1VisheshPani')
async def prakar1(request : Request):
    try:
        # Load template
        requestData = await request.json()
        villageId = requestData.get("villageID")
        district_id = requestData.get("district_id")
        taluka_id = requestData.get("taluka_id")
        gram_panchayat_id = requestData.get("gram_panchayat_id")
        
        checkbox = requestData.get("checkbox")

        # Call API - use base URL from request to avoid localhost issues in installer
        base_url = str(request.base_url).rstrip('/')
        if checkbox:
            template = env.get_template('namuna8VishehPaniPrakar1.html')
            async with httpx.AsyncClient() as client:
                response = await client.get(f'{base_url}/namuna8/recordresponses/property_records_by_gram_panchayat/1' ,
                params={"district_id" : district_id , "taluka_id" : taluka_id}, 
                timeout=300.0
            )
            if response.status_code != 200:
                raise Exception(f"API error {response.status_code}: {response.text}")
            
            response = response.json()
            data = []

            for village_name , records in response.items():
                data.append({
                    "villageName" : village_name,
                    "records" : records
                })

            if not isinstance(data, list):
                data = [data]  
        else:
            template = env.get_template('namuna8VishehPaniPrakar1.html')
            async with httpx.AsyncClient() as client:
                response = await client.get(f'{base_url}/namuna8/recordresponses/property_records_by_village/{villageId}' ,
                params={"district_id" : district_id , "taluka_id" : taluka_id , "gram_panchayat_id" : gram_panchayat_id},
                timeout=300.0)
            if response.status_code != 200:
                raise Exception(f"API error {response.status_code}: {response.text}")

            data = response.json()
            if not isinstance(data, list):
                data = [data]  

        if not data:
            return JSONResponse(
                status_code=404,
                content={
                    "success": False,
                    "message": "No records found for the given villageID.",
                    "data": {}
                }
            )

        # घर कर / पाणी कर Bank Scanner - only fetched/shown if the GP has turned
        # this on in Master settings.
        showBankScanner = False
        houseTaxQrUrl = None
        waterTaxQrUrl = None
        if gram_panchayat_id:
            try:
                async with httpx.AsyncClient() as client:
                    gp_resp = await client.get(f'{base_url}/location/gram-panchayats/{gram_panchayat_id}')
                if gp_resp.status_code == 200:
                    gp_data = gp_resp.json()
                    showBankScanner = bool(gp_data.get('show_bank_scanner_in_reports'))
                    if gp_data.get('house_tax_qr_url'):
                        houseTaxQrUrl = f'{base_url}/location/gram-panchayats/{gram_panchayat_id}/qr/house'
                    if gp_data.get('water_tax_qr_url'):
                        waterTaxQrUrl = f'{base_url}/location/gram-panchayats/{gram_panchayat_id}/qr/water'
            except Exception:
                pass

        # Render template
        if not isinstance(data, list):
            data = [data]
        # Extract top-level fields from the first record
        context = {
            'data': data,
            'gramPanchayat': data[0].get('gramPanchayat', ''),
            'village': data[0].get('village', ''),
            'taluka': data[0].get('taluka', ''),
            'jilha': data[0].get('jilha', ''),
            'yearFrom': data[0].get('yearFrom', ''),
            'yearTo': data[0].get('yearTo', ''),
            "tip" : data[0].get("tip" , ""),
            "pageNumber" : data[0].get("pageNumber" , ""),
            "showBankScanner": showBankScanner,
            "houseTaxQrUrl": houseTaxQrUrl,
            "waterTaxQrUrl": waterTaxQrUrl,
        }
        rendered_html = compact_register_html(template.render(**context))
        
        # Save output.html
        os.makedirs(static_dir, exist_ok=True)
        output_path = os.path.join(static_dir, 'output.html')
        with open(output_path, 'w', encoding='utf-8') as f:
            f.write(rendered_html)

        return JSONResponse(
            status_code=200,
            content={
                "success": True,
                "message": "Output file is created",
                "data": {}
            }
        )

    except Exception as e:
        return JSONResponse(
            status_code=500,
            content={
                "success": False,
                "message": f"Error: {str(e)}",
                "data": {}
            }
        )
        
@router.post('/prakar2VisheshPani')
async def prakar1(request : Request):
    try:
        # Load template
        requestData = await request.json()
        villageId = requestData.get("villageID")
        district_id = requestData.get("district_id")
        taluka_id = requestData.get("taluka_id")
        gram_panchayat_id = requestData.get("gram_panchayat_id")
        checkbox = requestData.get("checkbox")

        # Call API - use base URL from request to avoid localhost issues in installer
        base_url = str(request.base_url).rstrip('/')
        if checkbox:
            template = env.get_template('namuna8VishehPaniPrakar2.html')
            async with httpx.AsyncClient() as client:
                response = await client.get(f'{base_url}/namuna8/recordresponses/property_records_by_gram_panchayat/1' ,
                params={"district_id" : district_id , "taluka_id" : taluka_id},timeout=300.0
            )
            if response.status_code != 200:
                raise Exception(f"API error {response.status_code}: {response.text}")
            
            response = response.json()
            data = []

            for village_name , records in response.items():
                data.append({
                    "villageName" : village_name,
                    "records" : records
                })

            if not isinstance(data, list):
                data = [data]  
        else:
            template = env.get_template('namuna8VishehPaniPrakar2.html')
            async with httpx.AsyncClient() as client:
                response = await client.get(f'{base_url}/namuna8/recordresponses/property_records_by_village/{villageId}' ,
                params={"district_id" : district_id , "taluka_id" : taluka_id , "gram_panchayat_id" : gram_panchayat_id},
                timeout=300.0)
            if response.status_code != 200:
                raise Exception(f"API error {response.status_code}: {response.text}")

            data = response.json()
            if not isinstance(data, list):
                data = [data]  

        if not data:
            return JSONResponse(
                status_code=404,
                content={
                    "success": False,
                    "message": "No records found for the given villageID.",
                    "data": {}
                }
            )

        # घर कर / पाणी कर Bank Scanner - only fetched/shown if the GP has turned
        # this on in Master settings.
        showBankScanner = False
        houseTaxQrUrl = None
        waterTaxQrUrl = None
        if gram_panchayat_id:
            try:
                async with httpx.AsyncClient() as client:
                    gp_resp = await client.get(f'{base_url}/location/gram-panchayats/{gram_panchayat_id}')
                if gp_resp.status_code == 200:
                    gp_data = gp_resp.json()
                    showBankScanner = bool(gp_data.get('show_bank_scanner_in_reports'))
                    if gp_data.get('house_tax_qr_url'):
                        houseTaxQrUrl = f'{base_url}/location/gram-panchayats/{gram_panchayat_id}/qr/house'
                    if gp_data.get('water_tax_qr_url'):
                        waterTaxQrUrl = f'{base_url}/location/gram-panchayats/{gram_panchayat_id}/qr/water'
            except Exception:
                pass

        # Render template
        if not isinstance(data, list):
            data = [data]
        # Extract top-level fields from the first record
        context = {
            'data': data,
            'gramPanchayat': data[0].get('gramPanchayat', ''),
            'village': data[0].get('village', ''),
            'taluka': data[0].get('taluka', ''),
            'jilha': data[0].get('jilha', ''),
            'yearFrom': data[0].get('yearFrom', ''),
            'yearTo': data[0].get('yearTo', ''),
            "tip" : data[0].get("tip" , ""),
            "pageNumber" : data[0].get("pageNumber" , ""),
            "showBankScanner": showBankScanner,
            "houseTaxQrUrl": houseTaxQrUrl,
            "waterTaxQrUrl": waterTaxQrUrl,
        }
        rendered_html = compact_register_html(template.render(**context))
        
        # Save output.html
        os.makedirs(static_dir, exist_ok=True)
        output_path = os.path.join(static_dir, 'output.html')
        with open(output_path, 'w', encoding='utf-8') as f:
            f.write(rendered_html)

        return JSONResponse(
            status_code=200,
            content={
                "success": True,
                "message": "Output file is created",
                "data": {}
            }
        )

    except Exception as e:
        return JSONResponse(
            status_code=500,
            content={
                "success": False,
                "message": f"Error: {str(e)}",
                "data": {}
            }
        )
        
@router.post('/prakar3VisheshPani')
async def prakar1(request : Request):
    try:
        # Load template
        requestData = await request.json()
        villageId = requestData.get("villageID")
        district_id = requestData.get("district_id")
        taluka_id = requestData.get("taluka_id")
        gram_panchayat_id = requestData.get("gram_panchayat_id")
        checkbox = requestData.get("checkbox")

        # Call API - use base URL from request to avoid localhost issues in installer
        base_url = str(request.base_url).rstrip('/')
        if checkbox:
            template = env.get_template('namuna8VishehPaniPrakar3.html')
            async with httpx.AsyncClient() as client:
                response = await client.get(f'{base_url}/namuna8/recordresponses/property_records_by_gram_panchayat/1' ,
                params={"district_id" : district_id , "taluka_id" : taluka_id},timeout=300.0
            )
            if response.status_code != 200:
                raise Exception(f"API error {response.status_code}: {response.text}")
            
            response = response.json()
            data = []

            for village_name , records in response.items():
                data.append({
                    "villageName" : village_name,
                    "records" : records
                })

            if not isinstance(data, list):
                data = [data]  
        else:
            template = env.get_template('namuna8VishehPaniPrakar3.html')
            async with httpx.AsyncClient() as client:
                response = await client.get(f'{base_url}/namuna8/recordresponses/property_records_by_village/{villageId}' ,
                params={"district_id" : district_id , "taluka_id" : taluka_id , "gram_panchayat_id" : gram_panchayat_id},timeout=300.0)
            if response.status_code != 200:
                raise Exception(f"API error {response.status_code}: {response.text}")

            data = response.json()
            if not isinstance(data, list):
                data = [data]  

        if not data:
            return JSONResponse(
                status_code=404,
                content={
                    "success": False,
                    "message": "No records found for the given villageID.",
                    "data": {}
                }
            )

        # घर कर / पाणी कर Bank Scanner - only fetched/shown if the GP has turned
        # this on in Master settings.
        showBankScanner = False
        houseTaxQrUrl = None
        waterTaxQrUrl = None
        if gram_panchayat_id:
            try:
                async with httpx.AsyncClient() as client:
                    gp_resp = await client.get(f'{base_url}/location/gram-panchayats/{gram_panchayat_id}')
                if gp_resp.status_code == 200:
                    gp_data = gp_resp.json()
                    showBankScanner = bool(gp_data.get('show_bank_scanner_in_reports'))
                    if gp_data.get('house_tax_qr_url'):
                        houseTaxQrUrl = f'{base_url}/location/gram-panchayats/{gram_panchayat_id}/qr/house'
                    if gp_data.get('water_tax_qr_url'):
                        waterTaxQrUrl = f'{base_url}/location/gram-panchayats/{gram_panchayat_id}/qr/water'
            except Exception:
                pass

        # Render template
        if not isinstance(data, list):
            data = [data]
        # Extract top-level fields from the first record
        context = {
            'data': data,
            'gramPanchayat': data[0].get('gramPanchayat', ''),
            'village': data[0].get('village', ''),
            'taluka': data[0].get('taluka', ''),
            'jilha': data[0].get('jilha', ''),
            'yearFrom': data[0].get('yearFrom', ''),
            'yearTo': data[0].get('yearTo', ''),
            "tip" : data[0].get("tip" , ""),
            "pageNumber" : data[0].get("pageNumber" , ""),
            "showBankScanner": showBankScanner,
            "houseTaxQrUrl": houseTaxQrUrl,
            "waterTaxQrUrl": waterTaxQrUrl,
        }
        rendered_html = compact_register_html(template.render(**context))
        
        # Save output.html
        os.makedirs(static_dir, exist_ok=True)
        output_path = os.path.join(static_dir, 'output.html')
        with open(output_path, 'w', encoding='utf-8') as f:
            f.write(rendered_html)

        return JSONResponse(
            status_code=200,
            content={
                "success": True,
                "message": "Output file is created",
                "data": {}
            }
        )

    except Exception as e:
        return JSONResponse(
            status_code=500,
            content={
                "success": False,
                "message": f"Error: {str(e)}",
                "data": {}
            }
        )

@router.post('/single_print')
async def singlePrint(request : Request):
    try:
        requestData = await request.json()
        anuKramank = requestData.get("anuKramank")
        villageID = requestData.get("villageID")
        
        # Load template
        template = env.get_template('singlePrint1.html')

        # Call API
        try:
            async with httpx.AsyncClient() as client:
                response = await client.get(f'{localhost}/namuna8/recordresponses/property_record/{anuKramank}', params={
                    'district_id': requestData.get('district_id'),
                    'taluka_id': requestData.get('taluka_id'),
                    "village_id" : villageID,
                    'gram_panchayat_id': requestData.get('gram_panchayat_id')
                })
            if response.status_code != 200:
                raise Exception(f"API error {response.status_code}: {response.text}")
        except Exception as e:
           
            with open(file_path, "a", encoding="utf-8") as f:
                f.write(str(e))

        data = response.json()
        QRdata = {
            "srNO" : data.get('srNo') or "",
            "TotalArea" : data.get('total_arearinfoot') or "",
            "Construction" : data.get('total_arearinfoot') or "",
            "OpenSpace" : data['khaliJaga'][0].get('totalkhalijagaareainfoot') if data.get('khaliJaga') and len(data['khaliJaga']) > 0 else "",
            "TotalTax" : data.get('totaltax') or ""
        }
        QRCodeGeneration.createQRcode(QRdata)
        

        # Render template
        rendered_html = template.render(data)

        # Save output.html
        os.makedirs(static_dir, exist_ok=True)
        output_path = os.path.join(static_dir, 'output.html')
        with open(output_path, 'w', encoding='utf-8') as f:
            f.write(rendered_html)
            
        with open(file_path, "a", encoding="utf-8") as f:
            f.write("Reports are working well")

        return JSONResponse(
            status_code=200,
            content={
                "success": True,
                "message": "Output file is created",
                "data": {}
            }
        )
        

    except Exception as e:

        with open(file_path, "a", encoding="utf-8") as f:
            f.write(str(e))
        return JSONResponse(
            status_code=500,
            content={
                "success": False,
                "message": f"Error: {str(e)}",
                "data": {}
            }
        )

@router.post('/blank_print')
async def blankPrint(request: Request):
    # Prints an empty नमुना-8 form (same layout as single_print) for a village,
    # for field staff to fill by hand before computer entry - no property/anuKramank needed.
    try:
        requestData = await request.json()
        villageID = requestData.get("villageID")
        district_id = requestData.get("district_id")
        taluka_id = requestData.get("taluka_id")
        gram_panchayat_id = requestData.get("gram_panchayat_id")

        template = env.get_template('singlePrint1.html')

        base_url = str(request.base_url).rstrip('/')

        # कोरा फॉर्म - गाव/तालुका निवडले नसले तरी उघडला पाहिजे; जे id नाही त्याचे नाव रिकामे ठेवा.
        class _NoResp:
            status_code = 404
            def json(self):
                return {}

        async def _get(client, path, ident):
            if ident in (None, "", "null", "undefined"):
                return _NoResp()
            try:
                return await client.get(f'{base_url}{path}{ident}')
            except Exception:
                return _NoResp()

        async with httpx.AsyncClient() as client:
            district_resp = await _get(client, '/location/districts/', district_id)
            taluka_resp = await _get(client, '/location/talukas/', taluka_id)
            gp_resp = await _get(client, '/location/gram-panchayats/', gram_panchayat_id)
            village_resp = await _get(client, '/namuna8/village/', villageID)
            checklist_resp = await _get(client, '/namuna8/settings/checklist/get/', gram_panchayat_id)

        checklist_fields = {}
        if checklist_resp.status_code == 200:
            checklist_json = checklist_resp.json()
            checklist_fields = {k: v for k, v in checklist_json.items() if k not in ('id', 'gram_panchayat_id')}

        # घर कर / पाणी कर Bank Scanner QR - same gate as the filled single_print
        # (show_bank_scanner_in_reports toggle + the QR image actually uploaded).
        houseTaxQrUrl = None
        waterTaxQrUrl = None
        if gp_resp.status_code == 200:
            gp_data = gp_resp.json()
            if gp_data.get('show_bank_scanner_in_reports'):
                if gp_data.get('house_tax_qr_url'):
                    houseTaxQrUrl = f'{base_url}/location/gram-panchayats/{gram_panchayat_id}/qr/house'
                if gp_data.get('water_tax_qr_url'):
                    waterTaxQrUrl = f'{base_url}/location/gram-panchayats/{gram_panchayat_id}/qr/water'

        year_from = datetime.now().year
        year_to = year_from + 3

        data = {
            "id": "", "srNo": "", "propertyNumber": "", "propertyDescription": "",
            "gramPanchayat": gp_resp.json().get('name') if gp_resp.status_code == 200 else "",
            "village": village_resp.json().get('name') if village_resp.status_code == 200 else "",
            "taluka": taluka_resp.json().get('name') if taluka_resp.status_code == 200 else "",
            "jilha": district_resp.json().get('name') if district_resp.status_code == 200 else "",
            "yearFrom": f"{year_from}-{year_from + 1}",
            "yearTo": f"{year_to}-{year_to + 1}",
            "todays_date": date.today().strftime("%d-%m-%Y"),
            "photoURL": None,
            "bank_qr_code": None,
            "houseTaxQrUrl": houseTaxQrUrl,
            "waterTaxQrUrl": waterTaxQrUrl,
            "QRcodeURL": None,
            "total_arearinfoot": "", "totalareainmeters": "",
            "occupantName": "", "aadharNumber": "", "ownerName": "", "ownerWifeName": "", "mobileNumber": "",
            "roadName": "", "cityWardGatNumber": "",
            "areaEast": "", "areaWest": "", "areaNorth": "", "areaSouth": "",
            "totalArea": "",
            "boundaryEast": "", "boundaryWest": "", "boundaryNorth": "", "boundarySouth": "",
            "removeLightHealthTax": False, "applyCleaningTax": False, "applyToiletTax": False, "taxNotApplicable": False,
            "dwarPurv": False, "dwarPashchim": False, "dwarUttar": False, "dwarDakshin": False, "dwarNaav": "",
            "khaliJaga": [], "constructionType": [],
            "waterFacility1": "", "waterFacility2": "", "toilet": "", "house": "",
            # कोरा फॉर्म: रकमा 0 न दाखवता रिकाम्या (हाताने भरण्यासाठी)
            "totalCapitalValue": "", "totalHouseTax": "",
            "totalconstructionareainfoot": "", "totalconstructionareainmeter": "",
            "housingUnit": "",
            "lightingTax": "", "healthTax": "", "waterTax": "", "cleaningTax": "", "toiletTax": "",
            "sapanikar": "", "vpanikar": "", "totaltax": "",
            "userId": [], "villageId": str(villageID) if villageID else "",
            "creationAt": None, "updationAt": None, "remarks": ""
        }
        data.update(checklist_fields)
        # singlePrint1.html मध्ये blank=True असताना 0 / x / - / एकूण अशी स्थिर अक्षरे लपतात.
        # मालमत्ता QR बॉक्स रिकामा (मालमत्ता नसताना QR अर्थहीन).
        data["blank"] = True

        rendered_html = template.render(data)

        os.makedirs(static_dir, exist_ok=True)
        output_path = os.path.join(static_dir, 'output.html')
        with open(output_path, 'w', encoding='utf-8') as f:
            f.write(rendered_html)

        return JSONResponse(
            status_code=200,
            content={
                "success": True,
                "message": "Blank output file is created",
                "data": {}
            }
        )

    except Exception as e:
        with open(file_path, "a", encoding="utf-8") as f:
            f.write(str(e))
        return JSONResponse(
            status_code=500,
            content={
                "success": False,
                "message": f"Error: {str(e)}",
                "data": {}
            }
        )

@router.post('/single_printP1')
async def singlePrint(request : Request):
    try:
        requestData = await request.json()
        anuKramank = requestData.get("anuKramank")
        villageID = requestData.get("villageID")
        # Load template
        template = env.get_template('singlePrintP1.html')

        # Call API
        async with httpx.AsyncClient() as client:
            response = await client.get(f'{localhost}/namuna8/recordresponses/property_record/{anuKramank}', params={
                'district_id': requestData.get('district_id'),
                'taluka_id': requestData.get('taluka_id'),
                "village_id" : villageID,
                'gram_panchayat_id': requestData.get('gram_panchayat_id')
            })
        if response.status_code != 200:
            raise Exception(f"API error {response.status_code}: {response.text}")

        data = response.json()
        QRdata = {
            "srNO" : data.get('srNo') or "",
            "TotalArea" : data.get('total_arearinfoot') or "",
            "Construction" : data.get('total_arearinfoot') or "",
            "OpenSpace" : data['khaliJaga'][0].get('totalkhalijagaareainfoot') if data.get('khaliJaga') and len(data['khaliJaga']) > 0 else "",
            "TotalTax" : data.get('totaltax') or ""
            
        }
        QRCodeGeneration.createQRcode(QRdata)

        # Render template
        rendered_html = template.render(data)

        # Save output.html
        os.makedirs(static_dir, exist_ok=True)
        output_path = os.path.join(static_dir, 'output.html')
        with open(output_path, 'w', encoding='utf-8') as f:
            f.write(rendered_html)

        return JSONResponse(
            status_code=200,
            content={
                "success": True,
                "message": "Output file is created",
                "data": {}
            }
        )

    except Exception as e:
        return JSONResponse(
            status_code=500,
            content={
                "success": False,
                "message": f"Error: {str(e)}",
                "data": {}
            }
        )
    
@router.post('/single_printP2')
async def singlePrint(request : Request):
    try:
        # Load template
        requestData = await request.json()
        anuKramank = requestData.get("anuKramank")
        villageID = requestData.get("villageID")
        template = env.get_template('singlePrintP2.html')

        # Call API
        async with httpx.AsyncClient() as client:
            response = await client.get(f'{localhost}/namuna8/recordresponses/property_record/{anuKramank}', params={
                'district_id': requestData.get('district_id'),
                'taluka_id': requestData.get('taluka_id'),
                "village_id" : villageID,
                'gram_panchayat_id': requestData.get('gram_panchayat_id')
            })
        if response.status_code != 200:
            raise Exception(f"API error {response.status_code}: {response.text}")

        data = response.json()
        QRdata = {
            "srNO" : data.get('srNo') or "",
            "TotalArea" : data.get('total_arearinfoot') or "",
            "Construction" : data.get('total_arearinfoot') or "",
            "OpenSpace" : data['khaliJaga'][0].get('totalkhalijagaareainfoot') if data.get('khaliJaga') and len(data['khaliJaga']) > 0 else "",
            "TotalTax" : data.get('totaltax') or ""
            
        }
        QRCodeGeneration.createQRcode(QRdata)

        # Render template
        rendered_html = template.render(data)

        # Save output.html
        os.makedirs(static_dir, exist_ok=True)
        output_path = os.path.join(static_dir, 'output.html')
        with open(output_path, 'w', encoding='utf-8') as f:
            f.write(rendered_html)

        return JSONResponse(
            status_code=200,
            content={
                "success": True,
                "message": "Output file is created",
                "data": {}
            }
        )

    except Exception as e:
        return JSONResponse(
            status_code=500,
            content={
                "success": False,
                "message": f"Error: {str(e)}",
                "data": {}
            }
        )
    
def _filter_sr_range(data, requestData):
    # Print Range - सर्व मालमत्ता (900+) एकाच HTML मध्ये टाकल्या तर पान उघडायला ~40 सेकंद
    # लागतात. फ्रंटएंड "अ.क्र. पासून / पर्यंत" पाठवतो तेव्हा फक्त तेवढ्याच (srNo = छापलेला
    # अ.क्र.) ठेवा. दोन्ही रिकामे असल्यास पूर्वीसारखी सगळी यादी.
    def _int(v):
        try:
            return int(str(v).strip())
        except (TypeError, ValueError):
            return None
    sr_from = _int(requestData.get("fromSrNo"))
    sr_to = _int(requestData.get("toSrNo"))
    if sr_from is None and sr_to is None:
        return data
    if sr_from is not None and sr_to is not None and sr_from > sr_to:
        sr_from, sr_to = sr_to, sr_from
    out = []
    for r in data:
        n = _int(r.get("srNo")) if isinstance(r, dict) else None
        if n is None:
            continue
        if sr_from is not None and n < sr_from:
            continue
        if sr_to is not None and n > sr_to:
            continue
        out.append(r)
    return out


@router.post('/single_print_range')
async def singlePrint(request : Request):
    try:
        # Load template
        requestData = await request.json()
        villageId = requestData.get("villageID")
        district_id = requestData.get("district_id")
        taluka_id = requestData.get("taluka_id")
        gram_panchayat_id = requestData.get("gram_panchayat_id")
        template = env.get_template('singlePrintRange.html')

        # Call API - use base URL from request to avoid localhost issues in installer
        base_url = str(request.base_url).rstrip('/')
        async with httpx.AsyncClient() as client:
            response = await client.get(f'{base_url}/namuna8/recordresponses/property_records_by_village/{villageId}' ,
            params={"district_id" : district_id , "taluka_id" : taluka_id , "gram_panchayat_id" : gram_panchayat_id},timeout=300.0)
        if response.status_code != 200:
            raise Exception(f"API error {response.status_code}: {response.text}")

        data = response.json()
        # data = [
        #             {
        #     "id": "1",
        #     "srNo": 1,
        #     "propertyNumber": "जरीचेवखडकाचे",
        #     "propertyDescription": "दगड सिमेंट चुना अर्ध पक्के घर, आर सी सी",
        #     "gramPanchayat": "गट नं 6",
        #     "village": "गट नं 6",
        #     "taluka": "null",
        #     "jilha": "null",
        #     "yearFrom": 2024,
        #     "yearTo": 2027,
        #     "photoURL": "null",
        #     "QRcodeURL": "null",
        #     "total_arearinfoot": 9879.0,
        #     "totalareainmeters": 917.79,
        #     "occupantName": "स्वत:",
        #     "aadharNumber": "",
        #     "ownerName": "श्री रामराव पि.तत्तवराव पावडे",
        #     "roadName": "",
        #     "cityWardGatNumber": "",
        #     "areaEast": 133.5,
        #     "areaWest": 133.5,
        #     "areaNorth": 74.5,
        #     "areaSouth": 73.5,
        #     "totalArea": 9879.0,
        #     "boundaryEast": "पांडुरंग बाबाराव",
        #     "boundaryWest": "रस्ता वि. द. शाळा",
        #     "boundaryNorth": "बाजरीचे व खडकाचे",
        #     "boundarySouth": " खडकाचे",
        #     "removeLightHealthTax": "true",
        #     "applyCleaningTax": "true",
        #     "applyToiletTax": "false",
        #     "taxNotApplicable": "false",
        #     "khaliJaga": [
        #         {
        #             "constructiontype": "खाली जागा",
        #             "length": 8538.0,
        #             "width": 1,
        #             "year": 2025,
        #             "rate": "null",
        #             "floor": "null",
        #             "usage": "null",
        #             "capitalValue": 541133,
        #             "houseTax": 0,
        #             "usageBasedBuildingWeightageFactor": 1,
        #             "taxRates": "null",
        #             "totalkhalijagaareainfoot": 8538.0,
        #             "totalkhalijagaareainmeters": 793.21
        #         }
        #     ],
        #     "constructionType": [
        #         {
        #             "type": "दगड सिमेंट चुना अर्ध पक्के घर",
        #             "length": 494.0,
        #             "width": 1.0,
        #             "year": "1999",
        #             "rate": 14137.0,
        #             "floor": "तळमजला",
        #             "usage": "निवासी",
        #             "capitalValue": 541133,
        #             "houseTax": 406,
        #             "depreciation_rate": 70,
        #             "usageBasedBuildingWeightageFactor": 1,
        #             "taxRates": 0.75
        #         },
        #         {
        #             "type": "आर सी सी",
        #             "length": 847.0,
        #             "width": 1.0,
        #             "year": "2005",
        #             "rate": 17424.0,
        #             "floor": "तळमजला",
        #             "usage": "निवासी",
        #             "capitalValue": 541133,
        #             "houseTax": 541,
        #             "depreciation_rate": 75,
        #             "usageBasedBuildingWeightageFactor": 1,
        #             "taxRates": 1.0
        #         }
        #     ],
        #     "waterFacility1": "सामान्य पाणीकर",
        #     "waterFacility2": "सामान्य पाणीकर",
        #     "toilet": "आहे",
        #     "house": "आहे",
        #     "totalCapitalValue": 0,
        #     "totalHouseTax": 0,
        #     "housingUnit": "sqft",
        #     "lightingTax": 300,
        #     "healthTax": 300,
        #     "waterTax": 0,
        #     "cleaningTax": 300,
        #     "toiletTax": 0,
        #     "totaltax": 0,
        #     "userId": [
        #         2
        #     ],
        #     "villageId": "3",
        #     "creationAt": "2025-07-03T11:16:50.572730",
        #     "updationAt": "2025-07-03T11:16:50.572730"
        # },
        #             {
        #     "id": "1",
        #     "srNo": 1,
        #     "propertyNumber": "जरीचेवखडकाचे",
        #     "propertyDescription": "दगड सिमेंट चुना अर्ध पक्के घर, आर सी सी",
        #     "gramPanchayat": "गट नं 6",
        #     "village": "गट नं 6",
        #     "taluka": "null",
        #     "jilha": "null",
        #     "yearFrom": 2024,
        #     "yearTo": 2027,
        #     "photoURL": "null",
        #     "QRcodeURL": "null",
        #     "total_arearinfoot": 9879.0,
        #     "totalareainmeters": 917.79,
        #     "occupantName": "श्री रामराव पि.तत्तवराव पावडे"  ,
        #     "aadharNumber": "",
        #     "ownerName": "श्री रामराव पि.तत्तवराव पावडे",
        #     "roadName": "",
        #     "cityWardGatNumber": "",
        #     "areaEast": 133.5,
        #     "areaWest": 133.5,
        #     "areaNorth": 74.5,
        #     "areaSouth": 73.5,
        #     "totalArea": 9879.0,
        #     "boundaryEast": "पांडुरंग बाबाराव",
        #     "boundaryWest": "रस्ता वि. द. शाळा",
        #     "boundaryNorth": "बाजरीचे व खडकाचे",
        #     "boundarySouth": " खडकाचे",
        #     "removeLightHealthTax": "true",
        #     "applyCleaningTax": "true",
        #     "applyToiletTax": "false",
        #     "taxNotApplicable": "false",
        #     "khaliJaga": [
        #         {
        #             "constructiontype": "खाली जागा",
        #             "length": 8538.0,
        #             "width": 1,
        #             "year": 2025,
        #             "rate": "null",
        #             "floor": "null",
        #             "usage": "null",
        #             "capitalValue": 541133,
        #             "houseTax": 0,
        #             "usageBasedBuildingWeightageFactor": 1,
        #             "taxRates": "null",
        #             "totalkhalijagaareainfoot": 8538.0,
        #             "totalkhalijagaareainmeters": 793.21
        #         }
        #     ],
        #     "constructionType": [
        #         {
        #             "type": "दगड सिमेंट चुना अर्ध पक्के घर",
        #             "length": 494.0,
        #             "width": 1.0,
        #             "year": "1999",
        #             "rate": 14137.0,
        #             "floor": "तळमजला",
        #             "usage": "निवासी",
        #             "capitalValue": 541133,
        #             "houseTax": 406,
        #             "depreciation_rate": 70,
        #             "usageBasedBuildingWeightageFactor": 1,
        #             "taxRates": 0.75
        #         },
        #         {
        #             "type": "आर सी सी",
        #             "length": 847.0,
        #             "width": 1.0,
        #             "year": "2005",
        #             "rate": 17424.0,
        #             "floor": "तळमजला",
        #             "usage": "निवासी",
        #             "capitalValue": 541133,
        #             "houseTax": 541,
        #             "depreciation_rate": 75,
        #             "usageBasedBuildingWeightageFactor": 1,
        #             "taxRates": 1.0
        #         }
        #     ],
        #     "waterFacility1": "सामान्य पाणीकर",
        #     "waterFacility2": "सामान्य पाणीकर",
        #     "toilet": "आहे",
        #     "house": "आहे",
        #     "totalCapitalValue": 0,
        #     "totalHouseTax": 0,
        #     "housingUnit": "sqft",
        #     "lightingTax": 300,
        #     "healthTax": 300,
        #     "waterTax": 0,
        #     "cleaningTax": 300,
        #     "toiletTax": 0,
        #     "totaltax": 0,
        #     "userId": [
        #         2
        #     ],
        #     "villageId": "3",
        #     "creationAt": "2025-07-03T11:16:50.572730",
        #     "updationAt": "2025-07-03T11:16:50.572730"
        # }
        # ]
        
        # data = data * 100

        # Render template
        if not isinstance(data, list):
            data = [data]
        data = _filter_sr_range(data, requestData)
            
        context = {
                
        }
        rendered_html = template.render(data=data)


        # Save output.html
        os.makedirs(static_dir, exist_ok=True)
        output_path = os.path.join(static_dir, 'output.html')
        with open(output_path, 'w', encoding='utf-8') as f:
            f.write(rendered_html)

        return JSONResponse(
            status_code=200,
            content={
                "success": True,
                "message": "Output file is created",
                "data": {}
            }
        )

    except Exception as e:
        return JSONResponse(
            status_code=500,
            content={
                "success": False,
                "message": f"Error: {str(e)}",
                "data": {}
            }
        )
    
@router.post('/single_print_form')
async def singlePrint(request : Request):
    try:
        # Load template
        requestData = await request.json()
        anuKramank = requestData.get("anuKramank")
        villageID = requestData.get("villageID")
        template = env.get_template('singlePrintForm.html')

        # Call API
        async with httpx.AsyncClient() as client:
            response = await client.get(f'{localhost}/namuna8/recordresponses/property_record/{anuKramank}', params={
                'district_id': requestData.get('district_id'),
                'taluka_id': requestData.get('taluka_id'),
                "village_id" : villageID,
                'gram_panchayat_id': requestData.get('gram_panchayat_id')
            },timeout=300.0)
        if response.status_code != 200:
            raise Exception(f"API error {response.status_code}: {response.text}")

        data = response.json()

        # Render template
        rendered_html = template.render(data)

        # Save output.html
        os.makedirs(static_dir, exist_ok=True)
        output_path = os.path.join(static_dir, 'output.html')
        with open(output_path, 'w', encoding='utf-8') as f:
            f.write(rendered_html)

        return JSONResponse(
            status_code=200,
            content={
                "success": True,
                "message": "Output file is created",
                "data": {}
            }
        )

    except Exception as e:
        return JSONResponse(
            status_code=500,
            content={
                "success": False,
                "message": f"Error: {str(e)}",
                "data": {}
            }
        )
    
@router.post('/single_print_vishesh_pani')
async def singlePrint(request : Request):
    try:
        # Load template
        requestData = await request.json()
        anuKramank = requestData.get("anuKramank")
        villageID = requestData.get("villageID")
        template = env.get_template('singlePrintVishehPani.html')

        # Call API
        async with httpx.AsyncClient() as client:
            response = await client.get(f'{localhost}/namuna8/recordresponses/property_record/{anuKramank}', params={
                'district_id': requestData.get('district_id'),
                "village_id" : villageID,
                'taluka_id': requestData.get('taluka_id'),
                'gram_panchayat_id': requestData.get('gram_panchayat_id')
            },timeout=30.0)
        if response.status_code != 200:
            raise Exception(f"API error {response.status_code}: {response.text}")

        data = response.json()
        QRdata = {
            "srNO" : data.get('srNo') or "",
            "TotalArea" : data.get('total_arearinfoot') or "",
            "Construction" : data.get('total_arearinfoot') or "",
            "OpenSpace" : data['khaliJaga'][0].get('totalkhalijagaareainfoot') if data.get('khaliJaga') and len(data['khaliJaga']) > 0 else "",
            "TotalTax" : data.get('totaltax') or ""
            
        }
        QRCodeGeneration.createQRcode(QRdata)

        # Render template
        rendered_html = template.render(data)

        # Save output.html
        os.makedirs(static_dir, exist_ok=True)
        output_path = os.path.join(static_dir, 'output.html')
        with open(output_path, 'w', encoding='utf-8') as f:
            f.write(rendered_html)

        return JSONResponse(
            status_code=200,
            content={
                "success": True,
                "message": "Output file is created",
                "data": {}
            }
        )

    except Exception as e:
        return JSONResponse(
            status_code=500,
            content={
                "success": False,
                "message": f"Error: {str(e)}",
                "data": {}
            }
        )
    
@router.post('/single_print_vishesh_pani_range')
async def singlePrint(request : Request):
    try:
        # Load template
        requestData = await request.json()
        villageId = requestData.get("villageID")
        district_id = requestData.get("district_id")
        taluka_id = requestData.get("taluka_id")
        gram_panchayat_id = requestData.get("gram_panchayat_id")
        template = env.get_template('singlePrintVishehPaniRange.html')

        # Call API - use base URL from request to avoid localhost issues in installer
        base_url = str(request.base_url).rstrip('/')
        async with httpx.AsyncClient() as client:
            response = await client.get(f'{base_url}/namuna8/recordresponses/property_records_by_village/{villageId}' ,
            params={"district_id" : district_id , "taluka_id" : taluka_id , "gram_panchayat_id" : gram_panchayat_id},timeout=300.0)

        if response.status_code != 200:
            raise Exception(f"API error {response.status_code}: {response.text}")

        data = response.json()
        # data = [
        #             {
        #     "id": "1",
        #     "srNo": 1,
        #     "propertyNumber": "जरीचेवखडकाचे",
        #     "propertyDescription": "दगड सिमेंट चुना अर्ध पक्के घर, आर सी सी",
        #     "gramPanchayat": "गट नं 6",
        #     "village": "गट नं 6",
        #     "taluka": "null",
        #     "jilha": "null",
        #     "yearFrom": 2024,
        #     "yearTo": 2027,
        #     "photoURL": "null",
        #     "QRcodeURL": "null",
        #     "total_arearinfoot": 9879.0,
        #     "totalareainmeters": 917.79,
        #     "occupantName": "स्वत:",
        #     "aadharNumber": "",
        #     "ownerName": "श्री रामराव पि.तत्तवराव पावडे",
        #     "roadName": "",
        #     "cityWardGatNumber": "",
        #     "areaEast": 133.5,
        #     "areaWest": 133.5,
        #     "areaNorth": 74.5,
        #     "areaSouth": 73.5,
        #     "totalArea": 9879.0,
        #     "boundaryEast": "पांडुरंग बाबाराव",
        #     "boundaryWest": "रस्ता वि. द. शाळा",
        #     "boundaryNorth": "बाजरीचे व खडकाचे",
        #     "boundarySouth": " खडकाचे",
        #     "removeLightHealthTax": "true",
        #     "applyCleaningTax": "true",
        #     "applyToiletTax": "false",
        #     "taxNotApplicable": "false",
        #     "khaliJaga": [
        #         {
        #             "constructiontype": "खाली जागा",
        #             "length": 8538.0,
        #             "width": 1,
        #             "year": 2025,
        #             "rate": "null",
        #             "floor": "null",
        #             "usage": "null",
        #             "capitalValue": 541133,
        #             "houseTax": 0,
        #             "usageBasedBuildingWeightageFactor": 1,
        #             "taxRates": "null",
        #             "totalkhalijagaareainfoot": 8538.0,
        #             "totalkhalijagaareainmeters": 793.21
        #         }
        #     ],
        #     "constructionType": [
        #         {
        #             "type": "दगड सिमेंट चुना अर्ध पक्के घर",
        #             "length": 494.0,
        #             "width": 1.0,
        #             "year": "1999",
        #             "rate": 14137.0,
        #             "floor": "तळमजला",
        #             "usage": "निवासी",
        #             "capitalValue": 541133,
        #             "houseTax": 406,
        #             "depreciation_rate": 70,
        #             "usageBasedBuildingWeightageFactor": 1,
        #             "taxRates": 0.75
        #         },
        #         {
        #             "type": "आर सी सी",
        #             "length": 847.0,
        #             "width": 1.0,
        #             "year": "2005",
        #             "rate": 17424.0,
        #             "floor": "तळमजला",
        #             "usage": "निवासी",
        #             "capitalValue": 541133,
        #             "houseTax": 541,
        #             "depreciation_rate": 75,
        #             "usageBasedBuildingWeightageFactor": 1,
        #             "taxRates": 1.0
        #         }
        #     ],
        #     "waterFacility1": "सामान्य पाणीकर",
        #     "waterFacility2": "सामान्य पाणीकर",
        #     "toilet": "आहे",
        #     "house": "आहे",
        #     "totalCapitalValue": 0,
        #     "totalHouseTax": 0,
        #     "housingUnit": "sqft",
        #     "lightingTax": 300,
        #     "healthTax": 300,
        #     "waterTax": 0,
        #     "cleaningTax": 300,
        #     "toiletTax": 0,
        #     "totaltax": 0,
        #     "userId": [
        #         2
        #     ],
        #     "villageId": "3",
        #     "creationAt": "2025-07-03T11:16:50.572730",
        #     "updationAt": "2025-07-03T11:16:50.572730"
        # },
        #             {
        #     "id": "1",
        #     "srNo": 1,
        #     "propertyNumber": "जरीचेवखडकाचे",
        #     "propertyDescription": "दगड सिमेंट चुना अर्ध पक्के घर, आर सी सी",
        #     "gramPanchayat": "गट नं 6",
        #     "village": "गट नं 6",
        #     "taluka": "null",
        #     "jilha": "null",
        #     "yearFrom": 2024,
        #     "yearTo": 2027,
        #     "photoURL": "null",
        #     "QRcodeURL": "null",
        #     "total_arearinfoot": 9879.0,
        #     "totalareainmeters": 917.79,
        #     "occupantName": "श्री रामराव पि.तत्तवराव पावडे"  ,
        #     "aadharNumber": "",
        #     "ownerName": "श्री रामराव पि.तत्तवराव पावडे",
        #     "roadName": "",
        #     "cityWardGatNumber": "",
        #     "areaEast": 133.5,
        #     "areaWest": 133.5,
        #     "areaNorth": 74.5,
        #     "areaSouth": 73.5,
        #     "totalArea": 9879.0,
        #     "boundaryEast": "पांडुरंग बाबाराव",
        #     "boundaryWest": "रस्ता वि. द. शाळा",
        #     "boundaryNorth": "बाजरीचे व खडकाचे",
        #     "boundarySouth": " खडकाचे",
        #     "removeLightHealthTax": "true",
        #     "applyCleaningTax": "true",
        #     "applyToiletTax": "false",
        #     "taxNotApplicable": "false",
        #     "khaliJaga": [
        #         {
        #             "constructiontype": "खाली जागा",
        #             "length": 8538.0,
        #             "width": 1,
        #             "year": 2025,
        #             "rate": "null",
        #             "floor": "null",
        #             "usage": "null",
        #             "capitalValue": 541133,
        #             "houseTax": 0,
        #             "usageBasedBuildingWeightageFactor": 1,
        #             "taxRates": "null",
        #             "totalkhalijagaareainfoot": 8538.0,
        #             "totalkhalijagaareainmeters": 793.21
        #         }
        #     ],
        #     "constructionType": [
        #         {
        #             "type": "दगड सिमेंट चुना अर्ध पक्के घर",
        #             "length": 494.0,
        #             "width": 1.0,
        #             "year": "1999",
        #             "rate": 14137.0,
        #             "floor": "तळमजला",
        #             "usage": "निवासी",
        #             "capitalValue": 541133,
        #             "houseTax": 406,
        #             "depreciation_rate": 70,
        #             "usageBasedBuildingWeightageFactor": 1,
        #             "taxRates": 0.75
        #         },
        #         {
        #             "type": "आर सी सी",
        #             "length": 847.0,
        #             "width": 1.0,
        #             "year": "2005",
        #             "rate": 17424.0,
        #             "floor": "तळमजला",
        #             "usage": "निवासी",
        #             "capitalValue": 541133,
        #             "houseTax": 541,
        #             "depreciation_rate": 75,
        #             "usageBasedBuildingWeightageFactor": 1,
        #             "taxRates": 1.0
        #         }
        #     ],
        #     "waterFacility1": "सामान्य पाणीकर",
        #     "waterFacility2": "सामान्य पाणीकर",
        #     "toilet": "आहे",
        #     "house": "आहे",
        #     "totalCapitalValue": 0,
        #     "totalHouseTax": 0,
        #     "housingUnit": "sqft",
        #     "lightingTax": 300,
        #     "healthTax": 300,
        #     "waterTax": 0,
        #     "cleaningTax": 300,
        #     "toiletTax": 0,
        #     "totaltax": 0,
        #     "userId": [
        #         2
        #     ],
        #     "villageId": "3",
        #     "creationAt": "2025-07-03T11:16:50.572730",
        #     "updationAt": "2025-07-03T11:16:50.572730"
        # }
        # ]
        
        # data = data * 100

        # Render template
        if not isinstance(data, list):
            data = [data]
        data = _filter_sr_range(data, requestData)
        rendered_html = template.render(data=data)

        # Save output.html
        os.makedirs(static_dir, exist_ok=True)
        output_path = os.path.join(static_dir, 'output.html')
        with open(output_path, 'w', encoding='utf-8') as f:
            f.write(rendered_html)

        return JSONResponse(
            status_code=200,
            content={
                "success": True,
                "message": "Output file is created",
                "data": {}
            }
        )

    except Exception as e:
        return JSONResponse(
            status_code=500,
            content={
                "success": False,
                "message": f"Error: {str(e)}",
                "data": {}
            }
        )
    


_DEVANAGARI_DIGITS = str.maketrans('०१२३४५६७८९', '0123456789')


def parse_sr_list(value):
    """नेम प्लेट "ठराविक अ.क्र." यादी - "401, 402, 403" किंवा "401-404" किंवा दोन्ही
    मिसळून ("3, 7, 10-12"), मराठी अंकही (४०१) चालतात. यादी (list) दिली तरी चालते.
    (lo, hi) ranges परत करतो; चुकीचा तुकडा असल्यास ValueError."""
    if isinstance(value, (list, tuple)):
        value = ",".join(str(v) for v in value)
    text = str(value or "").translate(_DEVANAGARI_DIGITS).replace('–', '-').replace('—', '-')
    text = re.sub(r'\s*-\s*', '-', text)
    ranges = []
    for token in re.split(r'[,\s;]+', text):
        if not token:
            continue
        m = re.fullmatch(r'(\d+)(?:-(\d+))?', token)
        if not m:
            raise ValueError(token)
        lo = int(m.group(1))
        hi = int(m.group(2)) if m.group(2) else lo
        ranges.append((min(lo, hi), max(lo, hi)))
    return ranges


@router.post('/nameplate_sheet')
async def nameplate_sheet(request: Request):
    """डिजिटल नेम प्लेट - many QR name plates arranged on one 12x18in sheet,
    at a uniform, configurable plate size (default 6x5in) for consistent
    machine cutting. Follows the same open-HTML-and-let-the-browser-print-to-PDF
    pattern used by every other report in this app.

    पूर्ण गावाचं पान मोठं (~10 MB) होतं, म्हणून भागांत (parts) काढता येतं - पर्यायी:
      partSize + part     : उदा. partSize=300, part=2 -> 301 ते 600 वी मालमत्ता (यादीतील क्रमाने)
      fromSrNo / toSrNo   : अ.क्र. पासून - पर्यंत (दोन्ही धरून)
      srNos               : ठराविक अ.क्र. - "401, 402, 403" / "401-404" (parse_sr_list)
    काहीच न दिल्यास पूर्ण गाव, पूर्वीप्रमाणेच."""
    try:
        requestData = await request.json()
        villageId = requestData.get("villageID")
        district_id = requestData.get("district_id")
        taluka_id = requestData.get("taluka_id")
        gram_panchayat_id = requestData.get("gram_panchayat_id")
        plate_width_in = requestData.get("plateWidthIn", 6)
        plate_height_in = requestData.get("plateHeightIn", 5)
        part_size = int(requestData.get("partSize") or 0)
        part_no = int(requestData.get("part") or 1)
        from_sr = requestData.get("fromSrNo")
        to_sr = requestData.get("toSrNo")
        sr_nos = requestData.get("srNos")
        try:
            sr_ranges = parse_sr_list(sr_nos)
        except ValueError as bad:
            return JSONResponse(
                status_code=400,
                content={"success": False, "message": f"अ.क्र. यादी चुकीची आहे: '{bad}' (उदा. 401, 402, 403 किंवा 401-404)", "data": {}}
            )
        if sr_nos not in (None, "", []) and not sr_ranges:
            return JSONResponse(
                status_code=400,
                content={"success": False, "message": "कृपया अ.क्र. लिहा (उदा. 401, 402, 403 किंवा 401-404)", "data": {}}
            )

        base_url = str(request.base_url).rstrip('/')
        async with httpx.AsyncClient() as client:
            response = await client.get(
                f'{base_url}/namuna8/recordresponses/property_records_by_village/{villageId}',
                params={"district_id": district_id, "taluka_id": taluka_id, "gram_panchayat_id": gram_panchayat_id},
                timeout=300.0,
            )
            gp_resp = await client.get(f'{base_url}/location/gram-panchayats/{gram_panchayat_id}')
        if response.status_code != 200:
            raise Exception(f"API error {response.status_code}: {response.text}")

        gp_data = gp_resp.json() if gp_resp.status_code == 200 else {}
        parent_gp_name = gp_data.get('parent_gram_panchayat_name')
        year_label = f"{datetime.now().year}-{datetime.now().year + 1}"
        # घर कर / पाणी कर Bank Scanner QR (Master) - Bank Scanner चालू व QR अपलोड असेल
        # तरच, प्रत्येक प्लेटच्या तळाशी डावीकडे / उजवीकडे (क्लायंट, 24-नोव्हें 2026)
        house_tax_qr_url = water_tax_qr_url = None
        if gram_panchayat_id and gp_data.get('show_bank_scanner_in_reports'):
            if gp_data.get('house_tax_qr_url'):
                house_tax_qr_url = f'/location/gram-panchayats/{gram_panchayat_id}/qr/house'
            if gp_data.get('water_tax_qr_url'):
                water_tax_qr_url = f'/location/gram-panchayats/{gram_panchayat_id}/qr/water'

        properties = response.json()
        if not isinstance(properties, list):
            properties = [properties]
        total_count = len(properties)

        # भाग निवड (पर्यायी) - अ.क्र. पासून/पर्यंत, किंवा partSize चे part वे भाग
        def _sr(prop):
            try:
                return int(prop.get("srNo"))
            except (TypeError, ValueError):
                return None
        if from_sr not in (None, "") or to_sr not in (None, ""):
            lo = int(from_sr) if from_sr not in (None, "") else None
            hi = int(to_sr) if to_sr not in (None, "") else None
            properties = [p for p in properties if _sr(p) is not None
                          and (lo is None or _sr(p) >= lo) and (hi is None or _sr(p) <= hi)]
        missing_sr_nos = []
        if sr_ranges:
            properties = [p for p in properties if _sr(p) is not None
                          and any(lo <= _sr(p) <= hi for lo, hi in sr_ranges)]
            # यादीतले पण गावात नसलेले अ.क्र. (फक्त सांगण्यासाठी; खूप मोठ्या range साठी मोजत नाही)
            if sum(hi - lo + 1 for lo, hi in sr_ranges) <= 10000:
                found = set(_sr(p) for p in properties)
                missing_sr_nos = sorted(set(n for lo, hi in sr_ranges for n in range(lo, hi + 1)) - found)
        if not properties and total_count and (from_sr not in (None, "") or to_sr not in (None, "") or sr_ranges):
            return JSONResponse(
                status_code=400,
                content={"success": False, "message": "दिलेल्या अ.क्र. (पासून - ते) मध्ये एकही मालमत्ता नाही.", "data": {}}
            )
        parts = 1
        if part_size > 0:
            parts = max(1, -(-len(properties) // part_size))
            part_no = min(max(1, part_no), parts)
            properties = properties[(part_no - 1) * part_size: part_no * part_size]

        # सगळे QR एकाच वेळी - same QR images as before (fast_qr), cache + parallel
        # मोबाईल / चतुःसीमा (दिशा) / खाली जागा प्लेटवर नाहीत - मोठ्या QR मध्ये, स्कॅन केल्यावर दिसतात
        qr_texts = [build_property_qr_text(prop, parent_gp_name, year_label, include_contact=True)
                    for prop in properties]
        os.makedirs(static_dir, exist_ok=True)
        qr_uris, qr_stats = fast_qr.png_data_uris(qr_texts, cache_path=os.path.join(static_dir, "qr_cache.sqlite"))

        tagline = "वेळेत कर भरा आणि गावाचा विकास साधा"
        plates = []
        for prop, qr_uri in zip(properties, qr_uris):
            plates.append({
                "sr_no": prop.get("srNo"),
                "gram_panchayat_name": prop.get("gramPanchayat"),
                "taluka_name": prop.get("taluka"),
                "district_name": prop.get("jilha"),
                "heading": build_gp_heading(prop.get("gramPanchayat"), prop.get("taluka"), prop.get("jilha"), parent_gp_name),
                "owner_name": prop.get("ownerName"),
                "occupant_name": prop.get("occupantName") or "स्वतः",
                "malmatta_kramank": prop.get("propertyNumber"),
                "total_area_sqft": prop.get("total_arearinfoot"),
                "construction_area_sqft": prop.get("totalconstructionareainfoot"),
                "tagline": tagline,
                "area_lines": build_area_lines(prop),
                "qrcode": qr_uri,
                "boundary_east": prop.get("boundaryEast"),
                "boundary_west": prop.get("boundaryWest"),
                "boundary_north": prop.get("boundaryNorth"),
                "boundary_south": prop.get("boundarySouth"),
            })

        # /ReportImages is mounted as a top-level static route (see main.py), so an
        # absolute URL path resolves correctly regardless of where output.html itself
        # is served from - a disk-relative path does not survive that HTTP indirection.
        template = env.get_template('nameplateSheet.html')
        rendered_html = template.render(
            plates=plates,
            report_images="/ReportImages",
            plate_width_in=plate_width_in,
            plate_height_in=plate_height_in,
            plates_per_row=requestData.get("platesPerRow", 2),
            # Print Range (पासून/ते किंवा अ.क्र. यादी) मधून एकच प्लेट -> पान = प्लेटचा आकार
            single_plate=len(plates) == 1 and (from_sr not in (None, "") or to_sr not in (None, "") or bool(sr_ranges)),
            house_tax_qr_url=house_tax_qr_url,
            water_tax_qr_url=water_tax_qr_url,
        )

        os.makedirs(static_dir, exist_ok=True)
        output_path = os.path.join(static_dir, 'output.html')
        with open(output_path, 'w', encoding='utf-8') as f:
            f.write(rendered_html)

        return JSONResponse(
            status_code=200,
            content={
                "success": True,
                "message": "Output file is created",
                "data": {
                    "count": len(plates),
                    "total": total_count,
                    "part": part_no if part_size > 0 else 1,
                    "parts": parts,
                    "fromSrNo": plates[0]["sr_no"] if plates else None,
                    "toSrNo": plates[-1]["sr_no"] if plates else None,
                    "missingSrNos": missing_sr_nos,
                    "qr": qr_stats,
                }
            }
        )

    except Exception as e:
        return JSONResponse(
            status_code=500,
            content={
                "success": False,
                "message": f"Error: {str(e)}",
                "data": {}
            }
        )
