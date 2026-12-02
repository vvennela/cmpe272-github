"""Package a Tableau worksheet with the selected daily shuttle counts."""
import csv
from io import BytesIO, StringIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

TEMPLATE = Path(__file__).resolve().parents[1] / "report_templates" / "tableau" / "utilization.twb"
COLUMNS = ("Service date", "Shuttle ID", "Shuttle", "Scheduled seats", "Assigned seats", "Open seats")


def tableau_workbook(rows):
    data = StringIO(newline="")
    writer = csv.writer(data)
    writer.writerow(COLUMNS)
    writer.writerows(rows)

    package = BytesIO()
    with ZipFile(package, "w", compression=ZIP_DEFLATED) as archive:
        archive.write(TEMPLATE, "Shuttle utilization.twb")
        archive.writestr("Data/utilization.csv", data.getvalue().encode("utf-8"))
    return package.getvalue()
