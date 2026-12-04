import csv
import datetime as dt
import html
import math
import re
import sqlite3
from contextlib import closing
from decimal import Decimal, localcontext
from itertools import chain
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from common import DatabaseError, blocks, bounded, identifier, json_string, publish_file, receipt, require_names
from common import sqlite_value, text_value
from sources import identify, sqlite_reader


FORMATS = {"csv", "tsv", "txt", "json", "jsonl", "xml", "html", "md", "sql", "xlsx", "docx", "pdf", "parquet"}
EXTENSION_ALIASES = {"markdown": "md", "ndjson": "jsonl", "htm": "html", "pq": "parquet"}
DOCUMENT_FORMATS = {"docx", "pdf"}


def sqlite_literal(value):
    value = sqlite_value(value)
    if value is None:
        return "NULL"
    if isinstance(value, (bytes, bytearray, memoryview)):
        return "X'" + bytes(value).hex() + "'"
    if isinstance(value, str):
        if "\x00" in value:
            return "CAST(X'" + value.encode("utf-8").hex() + "' AS TEXT)"
        return "'" + value.replace("'", "''") + "'"
    if isinstance(value, float) and math.isinf(value):
        return "-9e999" if value < 0 else "9e999"
    return str(int(value)) if isinstance(value, bool) else str(value)


def spreadsheet_text(value, null, safe):
    cell = text_value(value, null)
    if safe and isinstance(value, str) and re.match(r"^\s*[=+\-@]|^[\r\n\t]", value):
        return "'" + cell
    return cell


def write_text(path, data, rows, fmt, options):
    with path.open("w", encoding="utf-8", newline="") as out:
        if fmt in {"csv", "tsv", "txt"}:
            writer = csv.writer(out, delimiter=options.get("delimiter") or ("," if fmt == "csv" else "\t"))
            safe = options.get("spreadsheet_safe", False)
            writer.writerow([spreadsheet_text(name, "", safe) for name in data.names])
            for row in rows:
                writer.writerow([spreadsheet_text(value, options.get("null", ""), safe) for value in row])
        elif fmt in {"json", "jsonl"}:
            if fmt == "json":
                out.write("[")
            delimiter = ""
            for row in rows:
                encoded = json_string(dict(zip(data.names, row)), separators=(",", ":"))
                if fmt == "json":
                    out.write(delimiter + "\n" + encoded)
                    delimiter = ","
                else:
                    out.write(encoded + "\n")
            if fmt == "json":
                out.write(("\n" if delimiter else "") + "]\n")
        elif fmt == "xml":
            out.write('<?xml version="1.0" encoding="UTF-8"?>\n<dataset>\n')
            illegal = re.compile(r"[\x00-\x08\x0B\x0C\x0E-\x1F\uFFFE\uFFFF]")
            for row in rows:
                out.write("  <row>")
                for name, value in zip(data.names, row):
                    cell = text_value(value)
                    if illegal.search(name) or illegal.search(cell):
                        raise DatabaseError("This dataset contains text XML 1.0 cannot represent. Use JSONL or SQLite.")
                    attribute = ' null="true"' if value is None else ""
                    out.write("<field name=" + quoteattr(name) + attribute + ">" + escape(cell) + "</field>")
                out.write("</row>\n")
            out.write("</dataset>\n")
        elif fmt == "html":
            out.write('<!doctype html><meta charset="utf-8"><title>Ocoos DB export</title>'
                      '<style>body{font:15px system-ui;margin:30px;color:#242038}'
                      'table{border-collapse:collapse}th,td{padding:.55em .8em;border:1px solid #d9d4e6;'
                      'white-space:pre-wrap;text-align:left}th{background:#eee9f7}</style><table><thead><tr>')
            out.write("".join("<th>" + html.escape(name) + "</th>" for name in data.names) + "</tr></thead><tbody>\n")
            for row in rows:
                out.write("<tr>" + "".join("<td>" + html.escape(text_value(value)) + "</td>" for value in row) + "</tr>\n")
            out.write("</tbody></table>\n")
        elif fmt == "md":
            def markdown(row):
                return "| " + " | ".join(
                    html.escape(text_value(value)).replace("\\", "\\\\").replace("|", "\\|")
                    .replace("\r", "").replace("\n", "<br>") for value in row
                ) + " |\n"
            out.write(markdown(data.names) + markdown(["---"] * len(data.names)))
            for row in rows:
                out.write(markdown(row))
        else:
            table = identifier(options.get("table") or "data")
            columns = ", ".join(map(identifier, data.names))
            out.write(f"BEGIN TRANSACTION;\nCREATE TABLE {table} ({columns});\n")
            for row in rows:
                values = ", ".join(map(sqlite_literal, row))
                out.write(f"INSERT INTO {table} VALUES ({values});\n")
            out.write("COMMIT;\n")


def write_xlsx(path, data, rows):
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell
    from openpyxl.styles import Font, PatternFill

    if len(data.names) > 16384:
        raise DatabaseError("Excel accepts at most 16,384 columns per sheet.")
    workbook = Workbook(write_only=True)

    def cell(sheet, value, header=False):
        if isinstance(value, int) and abs(value) >= 10**15:
            value = str(value)
        elif isinstance(value, float) and not math.isfinite(value):
            value = text_value(value)
        elif value is not None and not isinstance(value, (int, float, bool, str)):
            value = text_value(value)
        if isinstance(value, str) and len(value.encode("utf-16-le")) > 65534:
            raise DatabaseError("An Excel cell exceeds 32,767 characters.")
        item = WriteOnlyCell(sheet, value=value)
        if isinstance(value, str):
            item.data_type = "s"
        if header:
            item.font = Font(bold=True, color="FFFFFF")
            item.fill = PatternFill("solid", fgColor="442E72")
        return item

    def new_sheet(number):
        sheet = workbook.create_sheet("Data" if number == 1 else f"Data {number}")
        sheet.freeze_panes = "A2"
        sheet.append([cell(sheet, name, True) for name in data.names])
        return sheet

    sheet = new_sheet(1)
    try:
        for index, row in enumerate(rows):
            if index and index % 1048575 == 0:
                sheet.close()
                sheet = new_sheet(index // 1048575 + 1)
            sheet.append([cell(sheet, value) for value in row])
        workbook.save(path)
    finally:
        for sheet in workbook.worksheets:
            if not sheet.closed:
                sheet.close()
            if sheet._writer is not None and Path(sheet._writer.out).exists():
                sheet._writer.cleanup()
        workbook.close()


def write_docx(path, data, rows, title):
    from docx import Document

    document = Document()
    document.add_heading(title, level=1)
    if len(data.names) <= 8:
        table = document.add_table(rows=1, cols=len(data.names))
        table.style = "Light Shading Accent 1"
        for cell, name in zip(table.rows[0].cells, data.names):
            cell.text = name
        for row in rows:
            for cell, value in zip(table.add_row().cells, row):
                cell.text = text_value(value)
    else:
        for number, row in enumerate(rows, 1):
            document.add_heading(f"Record {number}", level=2)
            for name, value in zip(data.names, row):
                line = document.add_paragraph()
                line.add_run(name + "  ").bold = True
                line.add_run(text_value(value))
    document.save(path)


def write_pdf(path, data, rows, title):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import landscape, letter
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import LongTable, Paragraph, SimpleDocTemplate, Spacer, TableStyle
    import os

    document = SimpleDocTemplate(str(path), pagesize=landscape(letter), title=title,
                                 leftMargin=36, rightMargin=36, topMargin=28, bottomMargin=30)
    candidates = [
        Path(__file__).with_name("fonts") / "NotoSans-Regular.ttf",
        Path("/System/Library/Fonts/Supplemental/Arial Unicode.ttf"),
        Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / "arial.ttf",
    ]
    available_font = next((font for font in candidates if font.is_file()), None)
    font_name = "Helvetica"
    if available_font is not None:
        pdfmetrics.registerFont(TTFont("OcoosSans", str(available_font)))
        font_name = "OcoosSans"
    cell_style = ParagraphStyle("cell", fontName=font_name, fontSize=8, leading=11, splitLongWords=True,
                                wordWrap="CJK", textColor=colors.HexColor("#242038"))
    heading = ParagraphStyle("heading", parent=cell_style, textColor=colors.white)
    title_style = getSampleStyleSheet()["Title"]
    title_style.fontName = font_name

    def cell(value, style=cell_style):
        return Paragraph(escape(text_value(value)).replace("\n", "<br/>"), style)

    width = document.width
    if len(data.names) <= 12:
        table_rows = [[cell(name, heading) for name in data.names]]
        table_rows.extend([cell(value) for value in row] for row in rows)
        widths = [width / len(data.names)] * len(data.names)
    else:
        table_rows = [[cell("Record", heading), cell("Field", heading), cell("Value", heading)]]
        for index, row in enumerate(rows, 1):
            table_rows.extend([cell(index), cell(name), cell(value)] for name, value in zip(data.names, row))
        widths = [width * 0.12, width * 0.28, width * 0.60]
    table = LongTable(table_rows, colWidths=widths, repeatRows=1, splitInRow=1)
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#442E72")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F3EFF9")]),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#D9D4E6")),
    ]))
    document.build([Paragraph(escape(title), title_style), Spacer(1, 12), table])


def duck_columns(data):
    batches = blocks(data.rows)
    first = next(batches, [])
    definitions = []
    conversions = []
    for index, column in enumerate(data.columns):
        values = [row[index] for row in first if row[index] is not None]
        types = {type(value) for value in values}
        native = (column.native_type or "").upper()
        decimal_hint = re.fullmatch(r"DECIMAL\((\d+),\s*(\d+)\)", native)
        if types and types <= {Decimal, int} and (Decimal in types or decimal_hint):
            scale = int(decimal_hint.group(2)) if decimal_hint else max(max(0, -Decimal(v).as_tuple().exponent) for v in values)
            if scale > 38:
                raise DatabaseError("Decimal scale exceeds DuckDB's limit. Cast the source column to text.")
            dtype = f"DECIMAL(38,{scale})"
            def convert_decimal(value, scale=scale):
                if type(value) not in {Decimal, int}:
                    raise ValueError
                with localcontext() as context:
                    context.prec = 78
                    value = Decimal(value)
                    quantized = value.quantize(Decimal(1).scaleb(-scale))
                    if value != quantized or len(quantized.as_tuple().digits) > 38:
                        raise ValueError
                    return quantized
            convert = convert_decimal
        elif types == {int} or (not types and native in {"INTEGER", "BIGINT", "SMALLINT", "TINYINT", "HUGEINT"}):
            dtype = "HUGEINT"
            convert = int
            types = {int}
        elif types == {bool} or (not types and native == "BOOLEAN"):
            dtype = "BOOLEAN"
            convert = bool
            types = {bool}
        elif types and types <= {int, float}:
            dtype = "DOUBLE"
            def exact_double(value):
                if type(value) not in {int, float}:
                    raise ValueError
                result = float(value)
                if isinstance(value, int) and int(result) != value:
                    raise ValueError
                return result
            convert = exact_double
        elif types and types <= {bytes, bytearray, memoryview}:
            dtype = "BLOB"
            convert = bytes
        elif types == {dt.date}:
            dtype = "DATE"
            convert = lambda value: value
        elif types == {dt.datetime} and len({value.utcoffset() is not None for value in values}) == 1:
            zoned = values[0].utcoffset() is not None
            dtype = "TIMESTAMPTZ" if zoned else "TIMESTAMP"
            def datetime_value(value, zoned=zoned):
                if (value.utcoffset() is not None) != zoned:
                    raise ValueError
                return value
            convert = datetime_value
        elif types == {str} or not types:
            dtype = "VARCHAR"
            convert = str
            types = {str}
        else:
            raise DatabaseError(f"Column {column.name!r} has values that need an explicit SQL cast for DuckDB or Parquet.")
        if dtype.startswith("DECIMAL") or dtype == "DOUBLE":
            types = {Decimal, int} if dtype.startswith("DECIMAL") else {int, float}
        definitions.append(f"{identifier(column.name)} {dtype}")
        conversions.append((types, convert))

    def convert_rows():
        for batch in chain([first], batches):
            for row in batch:
                converted = []
                for name, value, (types, convert) in zip(data.names, row, conversions):
                    try:
                        if value is not None and type(value) not in types:
                            raise ValueError
                        converted.append(None if value is None else convert(value))
                    except (ValueError, ArithmeticError) as error:
                        raise DatabaseError(f"Column {name!r} changed type or precision. Cast it explicitly in the query.") from error
                yield tuple(converted)

    return definitions, convert_rows()


def insert_duck(db, dataset, name):
    require_names(dataset.names, case_sensitive=False)
    definitions, rows = duck_columns(dataset)
    table = identifier(name)
    db.execute(f"CREATE TABLE {table} ({', '.join(definitions)})")
    parameters = ", ".join("?" for _ in dataset.names)
    count = 0
    for batch in blocks(rows):
        db.executemany(f"INSERT INTO {table} VALUES ({parameters})", batch)
        count += len(batch)
    return count


def export_file(path, dataset, fmt, options=None):
    options = options or {}
    if fmt not in FORMATS:
        raise DatabaseError(f"Unsupported export format {fmt!r}. Choose from {', '.join(sorted(FORMATS))}.")
    require_names(dataset.names, case_sensitive=fmt not in {"sql", "parquet"})
    title = options.get("title") or "Ocoos DB export"
    maximum = options.get("maximum") or (2000 if fmt in DOCUMENT_FORMATS else 0)
    count = 0

    def count_rows():
        nonlocal count
        for row in bounded(dataset.rows, maximum, "Export"):
            count += 1
            yield row

    with publish_file(path, overwrite=options.get("overwrite", False)) as temporary:
        if fmt == "parquet":
            import duckdb

            with closing(duckdb.connect(":memory:", config={"autoinstall_known_extensions": "false"})) as db:
                count = insert_duck(db, type(dataset)(dataset.columns, count_rows()), "data")
                db.table("data").write_parquet(str(temporary))
        elif fmt == "xlsx":
            write_xlsx(temporary, dataset, count_rows())
        elif fmt == "docx":
            write_docx(temporary, dataset, count_rows(), title)
        elif fmt == "pdf":
            write_pdf(temporary, dataset, count_rows(), title)
        else:
            write_text(temporary, dataset, count_rows(), fmt, options)
    return receipt(path, rows=count, columns=dataset.names, format=fmt)


def transfer_file(path, dataset, target_kind, target_table, *, append=False, dry_run=False):
    require_names(dataset.names, case_sensitive=False)
    if target_kind not in {"sqlite", "duckdb"}:
        raise DatabaseError("Choose SQLite or DuckDB as the local database destination.")
    if append and target_kind == "duckdb":
        raise DatabaseError("Use a new DuckDB file for this transfer. DuckDB append requires a reviewed native statement.")
    if not append and path.exists():
        raise DatabaseError("Select a new database file or choose append to an existing SQLite table.")
    if append and identify(path)["format"] != "sqlite":
        raise DatabaseError("The append destination is not a SQLite database.")
    if dry_run:
        return {"mode": "plan", "output": str(path), "format": target_kind, "target_table": target_table,
                "columns": dataset.names, "append": append}

    def create_sqlite(file):
        table = identifier(target_table)
        columns = ", ".join(map(identifier, dataset.names))
        slots = ", ".join("?" for _ in dataset.names)
        count = 0
        locator = file.as_uri() + "?mode=rw" if append else str(file)
        with closing(sqlite3.connect(locator, uri=append)) as db, db:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("BEGIN IMMEDIATE")
            if not append:
                db.execute(f"CREATE TABLE {table} ({columns})")
            else:
                actual = db.execute("SELECT type FROM sqlite_schema WHERE name=? COLLATE NOCASE", (target_table,)).fetchone()
                if actual != ("table",):
                    raise DatabaseError("Choose an existing SQLite table for append.")
            for batch in blocks(dataset.rows):
                written = db.executemany(f"INSERT INTO {table} ({columns}) VALUES ({slots})",
                                         (tuple(map(sqlite_value, row)) for row in batch))
                if written.rowcount != len(batch):
                    raise DatabaseError("The SQLite target did not accept every row. The transaction was rolled back.")
                count += written.rowcount
        return count

    if append:
        count = create_sqlite(path)
        return {"output": str(path), "rows": count, "columns": dataset.names, "format": target_kind,
                "target_table": target_table, "mode": "append"}
    with publish_file(path) as temporary:
        if target_kind == "sqlite":
            count = create_sqlite(temporary)
        else:
            import duckdb

            with closing(duckdb.connect(str(temporary), config={"enable_external_access": "false"})) as db:
                count = insert_duck(db, dataset, target_table)
    return receipt(path, rows=count, columns=dataset.names, format=target_kind, target_table=target_table, mode="create")


def backup_sqlite(source, destination):
    if identify(source)["format"] != "sqlite":
        raise DatabaseError("Native file backup currently supports SQLite.")
    with publish_file(destination) as temporary:
        with closing(sqlite_reader(source)) as read, closing(sqlite3.connect(temporary)) as write:
            read.backup(write)
            if write.execute("PRAGMA quick_check").fetchone() != ("ok",):
                raise DatabaseError("The SQLite backup failed its integrity check.")
    return receipt(destination, format="sqlite", integrity="ok")
