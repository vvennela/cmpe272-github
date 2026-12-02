"""Create an offline Power BI Desktop project for the selected utilization history."""
import base64
import io
import json
import zipfile

SCHEMAS = "https://developer.microsoft.com/json-schemas/fabric/"
PROJECT = "ShuttleScope"
REPORT = PROJECT + ".Report"
MODEL = PROJECT + ".SemanticModel"
TABLE = "Utilization"
COLUMNS = ("Service date", "Shuttle ID", "Shuttle", "Scheduled seats", "Assigned seats", "Open seats")


def _partition(rows):
    # Embed values as data, so quotes or line breaks in shuttle names never become M code.
    data = json.dumps(list(rows), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    encoded = base64.b64encode(data).decode("ascii")
    return {
        "name": TABLE,
        "mode": "import",
        "source": {"type": "m", "expression": [
            "let",
            f'    Rows = Json.Document(Binary.FromText("{encoded}", BinaryEncoding.Base64)),',
            "    Seats = Table.FromRows(Rows, {" + ", ".join(json.dumps(c) for c in COLUMNS) + "}),",
            '    Typed = Table.TransformColumnTypes(Seats, {{"Service date", type date}, {"Shuttle ID", Int64.Type}, '
            '{"Shuttle", type text}, {"Scheduled seats", Int64.Type}, {"Assigned seats", Int64.Type}, '
            '{"Open seats", Int64.Type}}, "en-US")',
            "in",
            "    Typed",
        ]},
    }


def _semantic_model(rows):
    columns = []
    for name, kind in zip(COLUMNS, ("dateTime", "int64", "string", "int64", "int64", "int64")):
        column = {"name": name, "dataType": kind, "sourceColumn": name, "summarizeBy": "none"}
        if name == "Service date":
            column.update(formatString="yyyy-MM-dd", annotations=[{"name": "UnderlyingDateTimeDataType", "value": "Date"}])
        columns.append(column)
    measures = [
        {"name": "Average open seats", "expression": "AVERAGE('Utilization'[Open seats])", "formatString": "#,0.0"},
        {"name": "Average assigned seats", "expression": "AVERAGE('Utilization'[Assigned seats])", "formatString": "#,0.0"},
        {"name": "Seat utilization", "expression": "DIVIDE(SUM('Utilization'[Assigned seats]), SUM('Utilization'[Scheduled seats]))", "formatString": "0.0%"},
    ]
    return {
        "name": PROJECT,
        "compatibilityLevel": 1601,
        "model": {
            "culture": "en-US",
            "defaultPowerBIDataSourceVersion": "powerBI_V3",
            "sourceQueryCulture": "en-US",
            "tables": [{"name": TABLE, "columns": columns, "partitions": [_partition(rows)], "measures": measures}],
        },
    }


def _field(name, kind):
    return {kind: {"Expression": {"SourceRef": {"Entity": TABLE}}, "Property": name}}


def _visual(kind, name, title, position, roles, sort=None):
    query = {"queryState": {}}
    for role, fields in roles.items():
        query["queryState"][role] = {"projections": [
            {"field": _field(field, field_type), "queryRef": f"{TABLE}.{field}", "nativeQueryRef": field}
            for field, field_type in fields
        ]}
    if sort:
        field, field_type, direction = sort
        query["sortDefinition"] = {"sort": [{"field": _field(field, field_type), "direction": direction}]}
    return {
        "$schema": SCHEMAS + "item/report/definition/visualContainer/1.0.0/schema.json",
        "name": name,
        "position": dict(zip(("x", "y", "width", "height", "tabOrder"), position)),
        "visual": {
            "visualType": kind, "query": query,
            "visualContainerObjects": {"title": [{"properties": {
                "show": {"expr": {"Literal": {"Value": "true"}}},
                "text": {"expr": {"Literal": {"Value": "'" + title + "'"}}},
            }}]},
        },
    }


def _report_visuals():
    return [
        _visual("clusteredBarChart", "Vacancies", "Average open seats per shuttle per service day", (16, 16, 624, 330, 0),
                {"Category": [("Shuttle", "Column")], "Y": [("Average open seats", "Measure")]},
                ("Average open seats", "Measure", "Descending")),
        _visual("lineChart", "Trend", "Daily seat utilization", (656, 16, 608, 330, 1),
                {"Category": [("Service date", "Column")], "Y": [("Seat utilization", "Measure")]},
                ("Service date", "Column", "Ascending")),
        _visual("tableEx", "SeatCounts", "Recorded assignments by date and shuttle", (16, 368, 1248, 336, 2),
                {"Values": [(name, "Column") for name in COLUMNS] + [("Seat utilization", "Measure")]},
                ("Service date", "Column", "Descending")),
    ]


def _document(family, schema_version, **properties):
    return {"$schema": f"{SCHEMAS}{family}/{schema_version}/schema.json", **properties}


def powerbi_project(rows):
    """Return a ZIP containing a linked PBIP report and its embedded import model."""
    definition = REPORT + "/definition"
    page = definition + "/pages/Utilization"
    files = {
        PROJECT + ".pbip": _document("pbip/pbipProperties", "1.0.0", version="1.0", artifacts=[{"report": {"path": REPORT}}]),
        REPORT + "/definition.pbir": _document("item/report/definitionProperties", "2.0.0", version="4.0",
                                              datasetReference={"byPath": {"path": "../" + MODEL}}),
        MODEL + "/definition.pbism": _document("item/semanticModel/definitionProperties", "1.0.0", version="4.0"),
        MODEL + "/model.bim": _semantic_model(rows),
        definition + "/version.json": _document("item/report/definition/versionMetadata", "1.0.0", version="2.0.0"),
        definition + "/report.json": _document("item/report/definition/report", "2.1.0", themeCollection={}),
        definition + "/pages/pages.json": _document("item/report/definition/pagesMetadata", "1.0.0",
                                                   pageOrder=["Utilization"], activePageName="Utilization"),
        page + "/page.json": _document("item/report/definition/page", "1.0.0", name="Utilization",
                                      displayName="Shuttle utilization", displayOption="FitToPage", width=1280, height=720),
    }
    for visual in _report_visuals():
        files[page + "/visuals/" + visual["name"] + "/visual.json"] = visual
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, document in files.items():
            archive.writestr(name, json.dumps(document, ensure_ascii=False, indent=2))
    return buffer.getvalue()
