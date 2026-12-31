"""数据合并工具 — Excel 数据读取、批量数据合并、条码/QR 码生成"""

import os
import tempfile
import csv
import codecs
from pathlib import Path
from string import Formatter
import uuid

from core.connection import get_connection
from core.models import ToolResult


def read_excel_data(path: str, sheet: int = 0, has_header: bool = True, encoding: str = "utf-8") -> ToolResult:
    """读取 Excel 数据源，返回行数据列表。sheet 为工作表索引（0-based）。"""
    if Path(path).suffix.lower()=='.csv':
        return _read_csv_data(path,has_header,encoding)
    try:
        import pandas as pd
    except ImportError:
        return ToolResult.fail("pandas 未安装，请执行 pip install pandas openpyxl xlrd")

    if not os.path.isfile(path):
        return ToolResult.fail(f"文件不存在: {path}")

    try:
        ext = os.path.splitext(path)[1].lower()
        if ext in (".xlsx", ".xlsm"):
            df = pd.read_excel(path, sheet_name=sheet, engine="openpyxl")
        elif ext == ".xls":
            df = pd.read_excel(path, sheet_name=sheet, engine="xlrd")
        else:
            return ToolResult.fail(f"不支持的文件格式: {ext}，支持 .xlsx/.xls/.csv")

        if has_header:
            records = df.to_dict(orient="records")
        else:
            df.columns = [f"col_{i}" for i in range(len(df.columns))]
            records = df.to_dict(orient="records")

        # 将 NaN 等转为 None
        clean_records = []
        for r in records:
            clean = {}
            for k, v in r.items():
                if pd.isna(v):
                    clean[k] = ""
                else:
                    clean[k] = str(v) if not isinstance(v, (int, float, bool, str)) else v
            clean_records.append(clean)

        return ToolResult.ok(
            f"读取成功: {len(clean_records)} 条记录",
            path=path,
            sheet=sheet,
            total=len(clean_records),
            records=clean_records,
            columns=list(df.columns),
        )
    except Exception as e:
        return ToolResult.fail(f"读取 Excel 失败: {e}")


def _read_csv_data(path,has_header,encoding="utf-8"):
    """Use stdlib CSV text values; never infer identifiers as numbers."""
    try:
        codec = 'utf-8-sig' if codecs.lookup(encoding).name == 'utf-8' else encoding
        with Path(path).open(encoding=codec, errors='strict', newline='') as stream:
            rows=[row for row in csv.reader(stream,strict=True) if row]
        if not rows:raise ValueError('CSV contains no rows')
        columns=rows.pop(0) if has_header else [f'col_{i}' for i in range(len(rows[0]))]
        if any(not value.strip() for value in columns) or len(set(columns))!=len(columns):
            raise ValueError('CSV needs distinct nonblank column names')
        if any(len(row)!=len(columns) for row in rows):raise ValueError('CSV row length differs from its header')
        records=[dict(zip(columns,row)) for row in rows]
        return ToolResult.ok('CSV read without type inference',path=path,sheet=0,total=len(records),
            records=records,columns=columns)
    except Exception as exc:return ToolResult.fail(str(exc),code='DATA_SOURCE_FAILED')


def _legacy_variants(template_path,records,names,output_dir):
    """Compatibility adapter; native work belongs to the verified modern pipeline."""
    from tools import data_merge_live
    try:
        if not records or len(records)!=len(names):raise ValueError('Every data record needs an output name')
        columns=list(records[0])
        if not columns or any(set(row)!=set(columns) for row in records):
            raise ValueError('Data records must use the same nonempty columns')
        from core.csv_fields import _validate_and_normalize_filename

        seen = set()
        for number, name in enumerate(names, 1):
            _validate_and_normalize_filename(name, "naming_pattern", number, seen)
        output=Path(output_dir).expanduser().resolve()
        data_merge_live.live._validated_destination(str(output/'merge-input-path.cdr'),suffixes={'.cdr'},overwrite=True)
        output.mkdir(parents=True,exist_ok=True)
        task_id='legacy-'+uuid.uuid4().hex
        source_dir=output/('.coreldraw-'+task_id+'-input');source_dir.mkdir()
        source=source_dir/'records.csv';filename_column='__coreldraw_filename__'
        while filename_column in columns: filename_column += '_'
        # Execution needs the CSV for resume. Only uncommitted planning inputs are disposable.
        planned = None
        owned = False
        try:
            # This is the native merge input, never a spreadsheet report. Preserve literal formulas.
            with source.open('x',encoding='utf-8-sig',newline='') as stream:
                owned = True
                writer=csv.DictWriter(stream,fieldnames=[*columns,filename_column]);writer.writeheader()
                for row,name in zip(records,names):
                    writer.writerow({**{key:'' if value is None else str(value) for key,value in row.items()},filename_column:name})
            field_map={key:[{'page_index':1,'target':key}] for key in columns}
            template=str(Path(template_path).expanduser().resolve())
            planned=data_merge_live.plan_data_merge(template,str(source),field_map,filename_column)
            if not planned.success:
                return planned
        finally:
            if planned is None or not planned.success:
                if owned:
                    source.unlink(missing_ok=True)
                source_dir.rmdir()
        result=data_merge_live.merge_csv_records(template_path=template,data_path=str(source),field_map=field_map,
            filename_column=filename_column,output_dir=str(output),request_id=task_id,
            expected_template_sha256=planned.data['template_sha256'],expected_data_sha256=planned.data['data_sha256'])
        if result.success:result.data.update(merge_input_csv=str(source),request_id=task_id,template=template)
        return result
    except Exception as exc:return ToolResult.fail(str(exc),code='LEGACY_DATA_MERGE_FAILED')


def merge_record(template_path: str, data: dict, output_path: str) -> ToolResult:
    """Replace exact named first-page text through bound operations; retain editable CDR."""
    path=Path(output_path).expanduser().resolve()
    if path.suffix.lower()!='.cdr':return ToolResult.fail('output_path must end with .cdr')
    result=_legacy_variants(template_path,[data],[path.name],str(path.parent))
    if result.success:result.data.update(output=str(path),replaced={key:str(value)[:30] for key,value in data.items()})
    return result


def batch_merge(template_path: str, data_path: str, output_dir: str, naming_pattern: str = "{room}",
                encoding: str = "utf-8") -> ToolResult:
    """Compatibility CSV/Excel adapter, with strict naming and per-file native verification."""
    read=read_excel_data(data_path,encoding=encoding)
    if not read.success:return read
    records=read.data['records'];columns=read.data['columns']
    try:
        for _,field,spec,conversion in Formatter().parse(naming_pattern):
            if field is not None and (field not in columns or spec or conversion):
                raise ValueError('naming_pattern supports only exact column placeholders such as {room}')
        names=[naming_pattern.format_map({key:'' if value is None else str(value) for key,value in row.items()}) for row in records]
    except Exception as exc:return ToolResult.fail(str(exc),code='DATA_MERGE_NAMING_FAILED')
    result=_legacy_variants(template_path,records,names,output_dir)
    if result.success:result.data.update(total=len(records),succeeded=len(records),failed=0,
        source_data_path=str(Path(data_path).resolve()),results=[{'index':i,'filename':Path(row['path']).name,
        'success':True,'error':''} for i,row in enumerate(result.data['outputs'])])
    return result


def generate_barcode(barcode_type: str, data: str, x: float, y: float, width: float, height: float) -> ToolResult:
    """生成条码并导入到 CorelDRAW。type 支持 code128/ean13/code39。"""
    try:
        import barcode
        from barcode.writer import SVGWriter
    except ImportError:
        return ToolResult.fail("python-barcode 未安装，请执行 pip install python-barcode")

    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    def _generate():
        type_map = {"code128": "code128", "ean13": "ean13", "code39": "code39"}
        if barcode_type not in type_map:
            raise ValueError(f"不支持的条码类型: {barcode_type}，可选: {', '.join(type_map.keys())}")

        bc_class = barcode.get_barcode_class(barcode_type)
        bc = bc_class(data, writer=SVGWriter())

        with tempfile.NamedTemporaryFile(suffix=".svg", delete=False) as tmp:
            svg_path = tmp.name
        try:
            bc.save(svg_path.replace(".svg", ""))
            final_svg = svg_path.replace(".svg", "") + ".svg" if os.path.exists(svg_path.replace(".svg", "") + ".svg") else svg_path
            if os.path.exists(final_svg):
                doc = conn.app.ActiveDocument
                doc.Import(final_svg)
                page = doc.ActivePage
                shapes = page.Shapes
                if shapes.Count > 0:
                    last_shape = shapes.Last
                    last_shape.SetPosition(x, y)
                    last_shape.SetSize(width, height)
                    last_shape.Name = f"barcode_{barcode_type}_{data}"
                    return {
                        "shape_id": str(last_shape.StaticID),
                        "type": barcode_type,
                        "data": data,
                        "x": x,
                        "y": y,
                        "width": width,
                        "height": height,
                    }
            raise RuntimeError("条码 SVG 生成失败")
        finally:
            for f in [svg_path, svg_path.replace(".svg", "") + ".svg"]:
                try:
                    os.remove(f)
                except Exception:
                    pass

    result = conn.safe_call(_generate)
    if result["success"]:
        return ToolResult.ok(f"条码已生成: {barcode_type} - {data}", **result["result"])
    return ToolResult.fail(result.get("error", "生成条码失败"))


def generate_qrcode(data: str, x: float, y: float, size: float) -> ToolResult:
    """生成 QR Code 并导入到 CorelDRAW。"""
    try:
        import qrcode
        import qrcode.image.svg
    except ImportError:
        return ToolResult.fail("qrcode 未安装，请执行 pip install qrcode[pil]")

    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    def _generate():
        factory = qrcode.image.svg.SvgImage
        qr = qrcode.QRCode(version=None, box_size=10, border=2)
        qr.add_data(data)
        qr.make(fit=True)
        img = qr.make_image(image_factory=factory)

        with tempfile.NamedTemporaryFile(suffix=".svg", delete=False) as tmp:
            svg_path = tmp.name
        try:
            img.save(svg_path)
            doc = conn.app.ActiveDocument
            doc.Import(svg_path)
            page = doc.ActivePage
            shapes = page.Shapes
            if shapes.Count > 0:
                last_shape = shapes.Last
                last_shape.SetPosition(x, y)
                last_shape.SetSize(size, size)
                last_shape.Name = f"qrcode_{data[:20]}"
                return {
                    "shape_id": str(last_shape.StaticID),
                    "type": "qr",
                    "data": data,
                    "x": x,
                    "y": y,
                    "size": size,
                }
            raise RuntimeError("QR Code 导入失败")
        finally:
            try:
                os.remove(svg_path)
            except Exception:
                pass

    result = conn.safe_call(_generate)
    if result["success"]:
        return ToolResult.ok(f"QR Code 已生成: {data[:30]}...", **result["result"])
    return ToolResult.fail(result.get("error", "生成 QR Code 失败"))
