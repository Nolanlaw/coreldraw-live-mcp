# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))

from tools import export as export_tools


class Status:
    connected = True


class Collection:
    def __init__(self, values):
        self.values = values
    @property
    def Count(self):
        return len(self.values)
    def __iter__(self):
        return iter(self.values)


class Layer:
    def __init__(self, visible, printable):
        self.Visible = visible
        self.Printable = printable


class Page:
    def __init__(self):
        self.SizeWidth = 210.0
        self.SizeHeight = 297.0
        self.Index = 1
        self.Shapes = Collection([object()])
        self.Layers = Collection([Layer(False, False), Layer(True, False)])
    def Activate(self):
        return None


class Settings:
    defaults={'ColorMode':3,'IncludeBleed':False,'Bleed':0.0,'CropMarks':False,
              'PublishRange':0,'PageRange':'','TextAsCurves':False,'EmbedFonts':True,
              'UseColorProfile':False,'ColorProfile':0,'pdfVersion':8,'ComplexFillsAsBitmaps':False}
    def __init__(self):
        for key,value in self.defaults.items():object.__setattr__(self,key,value)
    def __setattr__(self,key,value):
        if key not in self.defaults:raise AttributeError(key)
        object.__setattr__(self,key,value)


def test_pdf_does_not_write_an_unchanged_host_property_with_unimplemented_setter(tmp_path):
    class HostSettings(Settings):
        defaults={**Settings.defaults,'UseColorProfile':True}
        def __setattr__(self,key,value):
            if key=='UseColorProfile':raise RuntimeError('host setter is not implemented')
            super().__setattr__(key,value)
    doc=Document();doc.PDFSettings=HostSettings()
    result=export_tools.export_pdf_document(doc,tmp_path/'native.pdf')
    assert result['settings_restored'] is True
    assert result['effective_profile_settings']['UseColorProfile'] is True


def test_pdf_restores_compatibility_selector_after_a_coupled_option_setter(tmp_path):
    class CoupledSettings(Settings):
        def __setattr__(self,key,value):
            super().__setattr__(key,value)
            if key=='CropMarks' and value is False:object.__setattr__(self,'pdfVersion',8)
    doc=Document();doc.PDFSettings=CoupledSettings()
    before={k:getattr(doc.PDFSettings,k) for k in Settings.defaults}
    receipt=export_tools.export_pdf_document(doc,tmp_path/'coupled.pdf',crop_marks=True,pdfx_version='PDFX4')
    assert receipt['settings_restored']
    assert {k:getattr(doc.PDFSettings,k) for k in Settings.defaults}==before


def test_complex_fill_pdf_option_is_explicit_applied_and_restored(tmp_path):
    doc=Document();before=dict(vars(doc.PDFSettings))
    result=export_tools.export_pdf_document(doc,tmp_path/'complex.pdf',complex_fills_as_bitmaps=True)
    assert doc.published_settings['ComplexFillsAsBitmaps'] is True
    assert result['applied_settings']['ComplexFillsAsBitmaps'] is True
    assert result['settings_restored'] is True
    assert vars(doc.PDFSettings)==before


def test_legacy_zero_pdf_version_uses_native_reset_and_preserves_every_writable_field(tmp_path):
    class LegacySettings(Settings):
        defaults={**Settings.defaults,'pdfVersion':0,'Author':'original author',
                  'OpenPassword':'local-only-fixture','JP2QualityFactor':71}
        _prop_map_get_={key:None for key in defaults}
        _prop_map_put_={key:None for key in defaults}
        def __setattr__(self,key,value):
            super().__setattr__(key,1 if key=='pdfVersion' and value==0 else value)
        def Reset(self):
            for key,value in self.defaults.items():
                object.__setattr__(self,key,'' if key in ('Author','OpenPassword') else value)
    doc=Document();doc.PDFSettings=LegacySettings()
    before=dict(vars(doc.PDFSettings))
    receipt=export_tools.export_pdf_document(doc,tmp_path/'legacy-zero.pdf',pdfx_version='PDFX4')
    assert receipt['settings_restored']
    assert vars(doc.PDFSettings)==before
    assert 'local-only-fixture' not in str(receipt)


class ExportFilter:
    def __init__(self, path):
        self.path = path
    def Finish(self):
        Path(self.path).write_bytes(b"exported")


class Document:
    def __init__(self):
        self.ActivePage = Page()
        self.Unit = 3
        self.PDFSettings = Settings()
        self.clear_selection_calls = 0
    def ClearSelection(self):
        self.clear_selection_calls += 1
    def PublishToPDF(self, path):
        self.published_settings={k:getattr(self.PDFSettings,k) for k in Settings.defaults}
        Path(path).write_bytes(b"pdf")
    def Export(self, path, *args):
        Path(path).write_bytes(b'<svg xmlns="http://www.w3.org/2000/svg"/>' if args[0] == 1345 else b"export")
    def ExportEx(self, path, *args):
        raise RuntimeError("exercise documented fallback")
    def ExportBitmap(self, path, *args):
        return ExportFilter(path)


class App:
    def __init__(self, doc):
        self.ActiveDocument = doc
    def CreateRect(self, *args):
        self.last_rect = args
        return args
    def ConvertUnits(self, value, source, target):
        factors = {1: 25.4, 3: 1.0, 4: 10.0}
        return value * factors[source] / factors[target]


class Connection:
    def __init__(self):
        self.status = Status()
        self.doc = Document()
        self.app = App(self.doc)
        self.doc.Application = self.app
        self.timeouts = []
    def safe_call(self, func, *args, **kwargs):
        self.timeouts.append(kwargs.get("timeout"))
        try:
            return {"success": True, "result": func(*args)}
        except Exception as exc:
            return {"success": False, "result": None, "error": str(exc)}


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.conn = Connection()
        self.original_get_connection = export_tools.get_connection
        export_tools.get_connection = lambda: self.conn
        self.temp_dir = tempfile.TemporaryDirectory()

    def tearDown(self):
        export_tools.get_connection = self.original_get_connection
        self.temp_dir.cleanup()

    def path(self, name):
        return str(Path(self.temp_dir.name) / name)

    def test_all_single_export_functions_execute_without_closure_errors(self):
        calls = [
            (export_tools.export_pdf, self.path("a.pdf")),
            (export_tools.export_dxf, self.path("a.dxf")),
            (export_tools.export_ai, self.path("a.ai")),
            (export_tools.export_svg, self.path("a.svg")),
            (export_tools.export_png, self.path("a.png")),
            (export_tools.export_jpeg, self.path("a.jpg")),
            (export_tools.export_preview_png, self.path("preview.png")),
        ]
        for function, path in calls:
            with self.subTest(function=function.__name__):
                result = function(path)
                self.assertTrue(result.success, result.error)
                self.assertGreater(Path(path).stat().st_size, 0)
        self.assertEqual(self.conn.timeouts, [900.0] * len(calls))

    def test_preview_does_not_change_layer_state_or_selection(self):
        before = [(layer.Visible, layer.Printable) for layer in self.conn.doc.ActivePage.Layers]
        result = export_tools.export_preview_png(self.path("preview.png"))
        after = [(layer.Visible, layer.Printable) for layer in self.conn.doc.ActivePage.Layers]
        self.assertTrue(result.success, result.error)
        self.assertEqual(before, after)
        self.assertEqual(self.conn.doc.clear_selection_calls, 0)

    def test_inch_preview_preserves_units_and_uses_native_page_edges(self):
        doc = self.conn.doc
        doc.Unit = 1
        doc.ActivePage.SizeWidth, doc.ActivePage.SizeHeight = 8.0, 6.0
        doc.ActivePage.LeftX, doc.ActivePage.TopY = -2.0, 9.0
        result = export_tools.export_preview_png(self.path("inch.png"))
        self.assertTrue(result.success, result.error)
        self.assertEqual(doc.Unit, 1)
        width, height = export_tools._page_size_mm(doc)
        self.assertAlmostEqual(width, 203.2)
        self.assertAlmostEqual(height, 152.4)
        self.assertEqual(self.conn.app.last_rect, (-2.0, 3.0, 8.0, 6.0))

    def test_pdf_uses_real_v21_bleed_units_and_restores_settings(self):
        before=dict(vars(self.conn.doc.PDFSettings))
        result=export_tools.export_pdf(self.path('print.pdf'),color_profile='',bleed=3,crop_marks=True,pdfx_version='PDFX4')
        self.assertTrue(result.success,result.error)
        actual=self.conn.doc.published_settings
        self.assertEqual(actual['Bleed'],30000.0)  # 3 mm / 0.0001 mm; native PDF box verified
        self.assertEqual(actual['pdfVersion'],10)
        self.assertTrue(actual['IncludeBleed'])
        self.assertFalse(actual['TextAsCurves'])
        self.assertEqual(vars(self.conn.doc.PDFSettings),before)
        self.assertEqual(result.data['applied_settings']['Bleed'],30000.0)

    def test_pdf_rejects_a_silent_noop_setter_before_publishing(self):
        class NoOpBleed(Settings):
            def __setattr__(self,key,value):
                if key!='Bleed':super().__setattr__(key,value)
        self.conn.doc.PDFSettings=NoOpBleed()
        result=export_tools.export_pdf(self.path('noop.pdf'),color_profile='',bleed=3)
        self.assertFalse(result.success)
        self.assertFalse(Path(self.path('noop.pdf')).exists())

    def test_pdf_arbitrary_icc_name_is_not_reported_as_applied(self):
        result=export_tools.export_pdf(self.path('icc.pdf'),color_profile='invented-ICC-name')
        self.assertFalse(result.success)
        self.assertFalse(Path(self.path('icc.pdf')).exists())

    def test_pdf_settings_restored_when_publishing_fails(self):
        before=dict(vars(self.conn.doc.PDFSettings))
        def fail(path):raise RuntimeError('printer engine failed')
        self.conn.doc.PublishToPDF=fail
        result=export_tools.export_pdf(self.path('failed.pdf'),color_profile='',bleed=3)
        self.assertFalse(result.success)
        self.assertIn('printer engine failed',result.error)
        self.assertEqual(vars(self.conn.doc.PDFSettings),before)


if __name__ == "__main__":
    unittest.main()
