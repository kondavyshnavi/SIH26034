from flask import Flask, render_template, request, send_file
from PIL import Image, ImageEnhance, ImageFilter, ImageOps
import pytesseract
import re
from datetime import datetime, timedelta
import sqlite3
import os
import cv2
import numpy as np
import os
from werkzeug.utils import secure_filename

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.enums import TA_CENTER
from reportlab.platypus import (
    SimpleDocTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle
)

app = Flask(__name__)

UPLOAD_FOLDER = "uploads"
REPORT_FOLDER = "reports"

DATABASE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "history.db")

os.makedirs(UPLOAD_FOLDER, exist_ok=True)
os.makedirs(REPORT_FOLDER, exist_ok=True)

app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER

pytesseract.pytesseract.tesseract_cmd = (
    "/usr/bin/tesseract")


# =========================================================
# DATABASE
# =========================================================

def init_database():

    connection = sqlite3.connect(DATABASE)
    cursor = connection.cursor()

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            filename TEXT,
            upload_time TEXT,
            percentage INTEGER,
            status TEXT,
            mrp TEXT,
            quantity TEXT,
            fssai TEXT,
            ingredients TEXT,
            manufacturer TEXT,
            nutrition TEXT,
            expiry TEXT,
            qr TEXT
        )
    """)

    connection.commit()
    connection.close()
init_database()


def clean_old_history():

    connection = sqlite3.connect(DATABASE)
    cursor = connection.cursor()

    cutoff = (
        datetime.now() - timedelta(days=2)
    ).isoformat()

    cursor.execute(
        "DELETE FROM history WHERE upload_time < ?",
        (cutoff,)
    )

    connection.commit()
    connection.close()
init_database()


def get_history():

    clean_old_history()

    connection = sqlite3.connect(DATABASE)
    connection.row_factory = sqlite3.Row
    cursor = connection.cursor()

    cursor.execute("""
        SELECT *
        FROM history
        ORDER BY id DESC
    """)

    rows = cursor.fetchall()

    connection.close()

    return rows


def save_history(
    filename,
    percentage,
    status,
    details,
    qr_check
):

    connection = sqlite3.connect(DATABASE)
    cursor = connection.cursor()

    cursor.execute("""
        INSERT INTO history (
            filename,
            upload_time,
            percentage,
            status,
            mrp,
            quantity,
            fssai,
            ingredients,
            manufacturer,
            nutrition,
            expiry,
            qr
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        filename,
        datetime.now().isoformat(timespec="seconds"),
        percentage,
        status,
        details.get("MRP", "Not detected"),
        details.get("Net Quantity", "Not detected"),
        details.get("FSSAI", "Not detected"),
        details.get("Ingredients", "Not detected"),
        details.get("Manufacturer", "Not detected"),
        details.get("Nutrition", "Not detected"),
        details.get("Date", "Not detected"),
        qr_check.get("status", "Not detected")
    ))

    connection.commit()
    connection.close()


# =========================================================
# OCR
# =========================================================

def check_package(text):

    text_upper = text.upper()

    text_clean = re.sub(r"[|]", "I", text_upper)
    text_clean = re.sub(r"[ \t]+", " ", text_clean)

    # MRP
    mrp_match = re.search(
        r"\bMRP\b\s*[:\-]?\s*"
        r"(?:RS\.?|₹|INR)?\s*"
        r"(\d+(?:\.\d+)?)",
        text_clean
    )

    if mrp_match:
        mrp = "₹" + mrp_match.group(1)
    else:
        mrp = "Not detected"


    # NET QUANTITY
    quantity_match = re.search(
        r"(?:NET\s*(?:WT|WEIGHT|QTY|QUANTITY))"
        r"[^\d]{0,20}"
        r"(\d+(?:\.\d+)?)\s*"
        r"(G|GM|GMS|GRAM|GRAMS|KG|KGS|ML|L|LTR|LITRE|LITRES)\b",
        text_clean
    )

    if quantity_match:

        quantity = (
            quantity_match.group(1)
            + " "
            + quantity_match.group(2)
        )

    else:

        quantity_match = re.search(
            r"\b(\d+(?:\.\d+)?)\s*"
            r"(G|GM|GMS|GRAM|GRAMS|KG|KGS|ML|L|LTR|LITRE|LITRES)\b",
            text_clean
        )

        if quantity_match:
            quantity = quantity_match.group(0)
        else:
            quantity = "Not detected"


    # FSSAI
    fssai = "Not detected"

    fssai_match = re.search(
        r"FSSAI[\s\S]{0,100}?"
        r"(\d[\d\s\-]{12,20}\d)",
        text_upper
    )

    if fssai_match:

        number = re.sub(
            r"\D",
            "",
            fssai_match.group(1)
        )

        if len(number) == 14:
            fssai = number


    if fssai == "Not detected":

        numbers = re.findall(
            r"\b\d[\d\s\-]{12,20}\d\b",
            text_upper
        )

        for number in numbers:

            clean_number = re.sub(
                r"\D",
                "",
                number
            )

            if len(clean_number) == 14:
                fssai = clean_number
                break


    if (
        fssai == "Not detected"
        and "FSSAI" in text_upper
    ):
        fssai = "Found - number unclear"


    # INGREDIENTS
    ingredients = "Not detected"

    ingredient_patterns = [
        r"\bINGREDIENTS?\b",
        r"\bINGREDIANTS?\b",
        r"\bINGREDENTS?\b",
        r"\bINGREDIENT\b"
    ]

    for pattern in ingredient_patterns:

        if re.search(pattern, text_upper):
            ingredients = "Found"
            break


    if ingredients == "Not detected":

        if re.search(r"INGR[E3]D", text_upper):
            ingredients = "Found"


    # MANUFACTURER
    manufacturer = "Not detected"

    manufacturer_words = [
        "MANUFACTURER",
        "MANUFACTURED",
        "MANUFACTURING",
        "BRAND OWNER",
        "BRANDOWNER",
        "PACKAGED BY",
        "PACKED BY",
        "MARKETED BY",
        "MARKETING BY"
    ]

    for word in manufacturer_words:

        if word in text_upper:
            manufacturer = "Found"
            break


    # NUTRITION
    nutrition = "Not detected"

    nutrition_words = [
        "NUTRITIONAL INFORMATION",
        "NUTRITION INFORMATION",
        "NUTRITION",
        "ENERGY",
        "PROTEIN",
        "CARBOHYDRATE",
        "CARBOHYDRATES",
        "TOTAL FAT",
        "FAT",
        "SUGAR",
        "SODIUM",
        "CHOLESTEROL",
        "FIBRE",
        "FIBER"
    ]

    nutrition_count = 0

    for word in nutrition_words:

        if word in text_upper:
            nutrition_count += 1

    if nutrition_count >= 1:
        nutrition = "Found"


    # EXPIRY DATE
    date = "Not detected"

    date_patterns = [
        r"\b\d{1,2}[A-Z]{3}\d{2,4}\b",
        r"\b\d{1,2}\s+[A-Z]{3}\s+\d{2,4}\b",
        r"\b\d{1,2}[-/][A-Z]{3}[-/]\d{2,4}\b",
        r"\b\d{1,2}[/-]\d{1,2}[/-]\d{2,4}\b",
        r"\b[A-Z]{3,9}\s+\d{2,4}\b",
        r"\b\d{1,2}[/-]\d{4}\b"
    ]

    expiry_keywords = [
        "USE BY",
        "USEBY",
        "BEST BEFORE",
        "BESTBEFORE",
        "EXPIRY",
        "EXP",
        "VALID UPTO",
        "VALIDUPTO"
    ]

    for keyword in expiry_keywords:

        position = text_upper.find(keyword)

        if position != -1:

            nearby = text_upper[
                position:position + 120
            ]

            for pattern in date_patterns:

                date_match = re.search(
                    pattern,
                    nearby
                )

                if date_match:
                    date = date_match.group(0)
                    break

            if date != "Not detected":
                break


    if date == "Not detected":

        for pattern in date_patterns:

            date_match = re.search(
                pattern,
                text_upper
            )

            if date_match:
                date = date_match.group(0)
                break


    return {
        "MRP": mrp,
        "Net Quantity": quantity,
        "Date": date,
        "FSSAI": fssai,
        "Ingredients": ingredients,
        "Manufacturer": manufacturer,
        "Nutrition": nutrition
    }


# =========================================================
# DATE VALIDATION
# =========================================================

def validate_date(date_text):

    if (
        not date_text
        or date_text == "Not detected"
    ):

        return {
            "status": "NOT DETECTED",
            "message":
                "Expiry / use-by date was not detected."
        }


    try:

        cleaned = date_text.strip()

        months = {
            "JAN": "01",
            "FEB": "02",
            "MAR": "03",
            "APR": "04",
            "MAY": "05",
            "JUN": "06",
            "JUL": "07",
            "AUG": "08",
            "SEP": "09",
            "OCT": "10",
            "NOV": "11",
            "DEC": "12"
        }

        match = re.match(
            r"(\d{1,2})\s*([A-Z]{3})\s*(\d{2,4})",
            cleaned.upper()
        )

        if match:

            day = int(match.group(1))
            month = months.get(match.group(2))
            year = int(match.group(3))

            if year < 100:
                year += 2000

            expiry_date = datetime(
                year,
                int(month),
                day
            ).date()

        else:

            match = re.match(
                r"(\d{1,2})[/-]"
                r"(\d{1,2})[/-]"
                r"(\d{2,4})",
                cleaned
            )

            if match:

                day = int(match.group(1))
                month = int(match.group(2))
                year = int(match.group(3))

                if year < 100:
                    year += 2000

                expiry_date = datetime(
                    year,
                    month,
                    day
                ).date()

            else:

                return {
                    "status": "VERIFY DATE",
                    "message":
                        "Date detected but format needs verification."
                }


        today = datetime.now().date()

        days_left = (
            expiry_date - today
        ).days


        if days_left < 0:

            return {
                "status": "EXPIRED",
                "message":
                    f"Expired {abs(days_left)} days ago."
            }


        if days_left <= 30:

            return {
                "status": "EXPIRING SOON",
                "message":
                    f"Approximately {days_left} days remaining."
            }


        return {
            "status": "VALID",
            "message":
                f"Approximately {days_left} days remaining."
        }


    except Exception:

        return {
            "status": "VERIFY DATE",
            "message":
                "Date detected but could not be interpreted."
        }
# =========================================================
# QR CODE DETECTION
# =========================================================

def detect_qr(image):

    try:

        rgb_image = np.array(image)

        cv_image = cv2.cvtColor(
            rgb_image,
            cv2.COLOR_RGB2BGR
        )

        detector = cv2.QRCodeDetector()

        data, points, _ = detector.detectAndDecode(
            cv_image
        )

        if points is not None:

            return {
                "status": "QR CODE DETECTED",
                "message": "QR code detected.",
                "data": data
            }

        return {
            "status": "NOT DETECTED",
            "message": "No QR code detected.",
            "data": ""
        }

    except Exception:

        return {
            "status": "ERROR",
            "message": "QR detection failed.",
            "data": ""
        }


# =========================================================
# COMPLIANCE VALIDATION
# =========================================================

def validate_fields(details, date_check, qr_check):

    checks = {}

    # MRP
    if re.match(
        r"₹\d+(?:\.\d+)?$",
        details["MRP"]
    ):

        checks["MRP"] = {
            "status": "PASS",
            "passed": True,
            "value": details["MRP"],
            "message": "Valid MRP detected."
        }

    else:

        checks["MRP"] = {
            "status": "NEEDS VERIFICATION",
            "passed": False,
            "value": details["MRP"],
            "message": "MRP was not reliably detected."
        }


    # NET QUANTITY
    if re.search(
        r"\d+(?:\.\d+)?\s*"
        r"(G|GM|GMS|GRAM|GRAMS|KG|KGS|ML|L|LTR|LITRE|LITRES)\b",
        details["Net Quantity"].upper()
    ):

        checks["Net Quantity"] = {
            "status": "PASS",
            "passed": True,
            "value": details["Net Quantity"],
            "message": "Quantity detected."
        }

    else:

        checks["Net Quantity"] = {
            "status": "NEEDS VERIFICATION",
            "passed": False,
            "value": details["Net Quantity"],
            "message": "Quantity was not detected."
        }


    # FSSAI
    if re.fullmatch(
        r"\d{14}",
        details["FSSAI"]
    ):

        checks["FSSAI"] = {
            "status": "PASS",
            "passed": True,
            "value": details["FSSAI"],
            "message": "14-digit FSSAI number detected."
        }

    else:

        checks["FSSAI"] = {
            "status": "NEEDS VERIFICATION",
            "passed": False,
            "value": details["FSSAI"],
            "message": "Complete FSSAI number needs verification."
        }


    # INGREDIENTS
    if details["Ingredients"] == "Found":

        checks["Ingredients"] = {
            "status": "PASS",
            "passed": True,
            "value": "Found",
            "message": "Ingredients section detected."
        }

    else:

        checks["Ingredients"] = {
            "status": "NEEDS VERIFICATION",
            "passed": False,
            "value": "Not detected",
            "message": "Ingredients section not detected."
        }


    # MANUFACTURER
    if details["Manufacturer"] == "Found":

        checks["Manufacturer"] = {
            "status": "PASS",
            "passed": True,
            "value": "Found",
            "message": "Manufacturer information detected."
        }

    else:

        checks["Manufacturer"] = {
            "status": "NEEDS VERIFICATION",
            "passed": False,
            "value": "Not detected",
            "message": "Manufacturer information not detected."
        }


    # NUTRITION
    if details["Nutrition"] == "Found":

        checks["Nutrition"] = {
            "status": "PASS",
            "passed": True,
            "value": "Found",
            "message": "Nutrition information detected."
        }

    else:

        checks["Nutrition"] = {
            "status": "NEEDS VERIFICATION",
            "passed": False,
            "value": "Not detected",
            "message": "Nutrition information not detected."
        }


    # EXPIRY
    if date_check["status"] == "VALID":

        checks["Expiry Date"] = {
            "status": "PASS",
            "passed": True,
            "value": details["Date"],
            "message": date_check["message"]
        }

    elif date_check["status"] == "EXPIRED":

        checks["Expiry Date"] = {
            "status": "FAIL",
            "passed": False,
            "value": details["Date"],
            "message": date_check["message"]
        }

    else:

        checks["Expiry Date"] = {
            "status": "NEEDS VERIFICATION",
            "passed": False,
            "value": details["Date"],
            "message": date_check["message"]
        }


    # QR
    if qr_check["status"] == "QR CODE DETECTED":

        checks["QR Code"] = {
            "status": "PASS",
            "passed": True,
            "value": "Detected",
            "message": qr_check["message"]
        }

    else:

        checks["QR Code"] = {
            "status": "NEEDS VERIFICATION",
            "passed": False,
            "value": "Not detected",
            "message": qr_check["message"]
        }


    return checks


# =========================================================
# SCORE
# =========================================================

def calculate_percentage(checks):

    total = len(checks)

    passed = sum(
        1
        for item in checks.values()
        if item["passed"]
    )

    if total == 0:
        percentage = 0
    else:
        percentage = round(
            (passed / total) * 100
        )


    if percentage >= 80:
        status = "GOOD COMPLIANCE"

    elif percentage >= 50:
        status = "PARTIAL COMPLIANCE"

    else:
        status = "LOW COMPLIANCE"


    return percentage, status


# =========================================================
# PDF REPORT
# =========================================================

def create_pdf_report(
    filename,
    percentage,
    status,
    checks
):

    safe_name = re.sub(
        r"[^A-Za-z0-9_.-]",
        "_",
        filename
    )

    report_name = (
        "compliance_report_"
        + datetime.now().strftime(
            "%Y%m%d_%H%M%S"
        )
        + ".pdf"
    )

    report_path = os.path.join(
        REPORT_FOLDER,
        report_name
    )


    document = SimpleDocTemplate(
        report_path,
        pagesize=A4,
        rightMargin=40,
        leftMargin=40,
        topMargin=40,
        bottomMargin=40
    )


    styles = getSampleStyleSheet()

    title_style = ParagraphStyle(
        "ReportTitle",
        parent=styles["Title"],
        alignment=TA_CENTER,
        fontSize=22,
        spaceAfter=15
    )

    score_style = ParagraphStyle(
        "Score",
        parent=styles["Heading1"],
        alignment=TA_CENTER,
        fontSize=28,
        spaceAfter=10
    )


    story = []


    story.append(
        Paragraph(
            "Food Label Compliance Report",
            title_style
        )
    )

    story.append(
        Paragraph(
            f"Generated: {datetime.now().strftime('%d-%m-%Y %H:%M:%S')}",
            styles["Normal"]
        )
    )

    story.append(
        Spacer(1, 15)
    )


    story.append(
        Paragraph(
            f"Compliance Score: {percentage}%",
            score_style
        )
    )

    story.append(
        Paragraph(
            f"Overall Status: {status}",
            styles["Heading2"]
        )
    )

    story.append(
        Spacer(1, 15)
    )


    story.append(
        Paragraph(
            f"Uploaded File: {safe_name}",
            styles["Normal"]
        )
    )

    story.append(
        Spacer(1, 20)
    )


    table_data = [
        [
            "Check",
            "Status",
            "Value",
            "Message"
        ]
    ]


    for name, check in checks.items():

        table_data.append([
            name,
            check["status"],
            str(check["value"]),
            check["message"]
        ])


    table = Table(
        table_data,
        colWidths=[
            90,
            100,
            100,
            200
        ],
        repeatRows=1
    )


    table.setStyle(
        TableStyle([
            (
                "BACKGROUND",
                (0, 0),
                (-1, 0),
                colors.HexColor("#4f46e5")
            ),

            (
                "TEXTCOLOR",
                (0, 0),
                (-1, 0),
                colors.white
            ),

            (
                "FONTNAME",
                (0, 0),
                (-1, 0),
                "Helvetica-Bold"
            ),

            (
                "GRID",
                (0, 0),
                (-1, -1),
                0.5,
                colors.grey
            ),

            (
                "VALIGN",
                (0, 0),
                (-1, -1),
                "TOP"
            ),

            (
                "FONTSIZE",
                (0, 0),
                (-1, -1),
                8
            ),

            (
                "BOTTOMPADDING",
                (0, 0),
                (-1, -1),
                7
            ),

            (
                "TOPPADDING",
                (0, 0),
                (-1, -1),
                7
            )
        ])
    )


    story.append(table)

    story.append(
        Spacer(1, 20)
    )

    story.append(
        Paragraph(
            "Note: OCR-based results should be manually verified "
            "against the original package label before making "
            "a final compliance decision.",
            styles["Normal"]
        )
    )


    document.build(story)


    return report_path


# =========================================================
# HOME
# =========================================================

@app.route("/", methods=["GET", "POST"])
def home():

    result = ""
    details = {}
    checks = {}
    percentage = 0
    status = ""
    date_check = {}
    qr_check = {}
    report_file = ""

    history = get_history()


    if request.method == "POST":

        file = request.files.get("package")


        if not file or file.filename == "":

            result = "Error: Please select an image."

        else:

            try:

                original_filename = secure_filename(
                    file.filename
                )

                timestamp = datetime.now().strftime(
                    "%Y%m%d_%H%M%S"
                )

                saved_filename = (
                    timestamp
                    + "_"
                    + original_filename
                )

                filepath = os.path.join(
                    app.config["UPLOAD_FOLDER"],
                    saved_filename
                )

                file.save(filepath)


                # OPEN IMAGE
                original_image = Image.open(
                    filepath
                )

                original_image = ImageOps.exif_transpose(
                    original_image
                )

                original_image = original_image.convert(
                    "RGB"
                )


                # QR
                qr_check = detect_qr(
                    original_image
                )


                # OCR PREPROCESSING
                image = original_image.copy()

                image = image.resize(
                    (
                        image.width * 3,
                        image.height * 3
                    )
                )

                image = image.convert("L")

                image = ImageEnhance.Contrast(
                    image
                ).enhance(2.5)

                image = ImageEnhance.Sharpness(
                    image
                ).enhance(2)

                image = image.filter(
                    ImageFilter.SHARPEN
                )


                # OCR
                result = pytesseract.image_to_string(
                    image,
                    config="--psm 6"
                )


                # EXTRACT
                details = check_package(
                    result
                )


                # DATE
                date_check = validate_date(
                    details["Date"]
                )


                # VALIDATION
                checks = validate_fields(
                    details,
                    date_check,
                    qr_check
                )


                # SCORE
                percentage, status = (
                    calculate_percentage(
                        checks
                    )
                )


                # SAVE HISTORY
                save_history(
                    saved_filename,
                    percentage,
                    status,
                    details,
                    qr_check
                )


                # CREATE PDF
                report_path = create_pdf_report(
                    saved_filename,
                    percentage,
                    status,
                    checks
                )

                report_file = os.path.basename(
                    report_path
                )


                history = get_history()


            except Exception as e:

                result = (
                    "Error: "
                    + str(e)
                )


    return render_template(
        "index.html",
        result=result,
        details=details,
        checks=checks,
        percentage=percentage,
        status=status,
        date_check=date_check,
        qr_check=qr_check,
        history=history,
        report_file=report_file
    )


# =========================================================
# PDF DOWNLOAD
# =========================================================

@app.route("/download-report/<filename>")
def download_report(filename):

    safe_filename = secure_filename(
        filename
    )

    filepath = os.path.join(
        REPORT_FOLDER,
        safe_filename
    )

    if not os.path.exists(filepath):

        return "Report not found", 404


    return send_file(
        filepath,
        as_attachment=True,
        download_name=safe_filename
    )


# =========================================================
# HISTORY
# =========================================================

@app.route("/history")
def history_page():

    history = get_history()

    return render_template(
        "history.html",
        history=history
    )


# =========================================================
# START
# =========================================================

if __name__ == "__main__":

    init_database()

    app.run(
        host="127.0.0.1",
        port=5000,
        debug=True
    )