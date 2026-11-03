"""Regression test suite for CorelDRAW pure stdlib CSV data merge planner.

Tests strict CSV parsing, cell preservation (leading zeros, empty strings,
whitespace, quoted newlines, BMP CJK), header validation, field mapping validation,
Windows filename security rules, page ordering, deterministic hashing, and batch limits.
"""

from __future__ import annotations

import hashlib
import json
import unittest

from core.data_merge import DataMergeError, plan_csv_merge


class TestBasicMergePlanning(unittest.TestCase):
    """Basic end-to-end merge planning functionality."""

    def test_standard_two_row_merge(self):
        csv_text = (
            "Name,Title,File\n"
            "Alice,Lead Engineer,alice_badge\n"
            "Bob,Senior Designer,bob_badge\n"
        )
        field_map = {
            "Name": [{"page_index": 1, "target": "txt_name"}],
            "Title": [{"page_index": 1, "target": "txt_title"}],
        }
        plan = plan_csv_merge(csv_text, field_map, "File")

        self.assertEqual(plan["columns"], ["Name", "Title", "File"])
        expected_src_sha = hashlib.sha256(csv_text.encode("utf-8")).hexdigest()
        self.assertEqual(plan["source_sha256"], expected_src_sha)
        self.assertEqual(len(plan["records"]), 2)

        rec1 = plan["records"][0]
        self.assertEqual(rec1["row_number"], 1)
        self.assertEqual(rec1["filename"], "alice_badge.cdr")
        self.assertEqual(rec1["values"], {"Name": "Alice", "Title": "Lead Engineer", "File": "alice_badge"})
        self.assertEqual(len(rec1["pages"]), 1)
        self.assertEqual(rec1["pages"][0]["page_index"], 1)
        self.assertEqual(
            rec1["pages"][0]["operations"],
            [
                {"op": "text.set_content", "target": "txt_name", "value": "Alice"},
                {"op": "text.set_content", "target": "txt_title", "value": "Lead Engineer"},
            ],
        )

        rec2 = plan["records"][1]
        self.assertEqual(rec2["row_number"], 2)
        self.assertEqual(rec2["filename"], "bob_badge.cdr")

    def test_unmapped_columns_preserved_in_values_and_hash(self):
        csv_text = "ID,Name,Notes,File\n101,Charlie,Confidential,charlie\n"
        field_map = {
            "Name": [{"page_index": 1, "target": "txt_name"}],
        }
        plan = plan_csv_merge(csv_text, field_map, "File")
        rec = plan["records"][0]
        self.assertIn("ID", rec["values"])
        self.assertIn("Notes", rec["values"])
        self.assertEqual(rec["values"]["Notes"], "Confidential")

        # Verify hash includes all ordered columns
        expected_json = json.dumps(
            {"ID": "101", "Name": "Charlie", "Notes": "Confidential", "File": "charlie"},
            ensure_ascii=False,
            separators=(",", ":"),
        )
        self.assertEqual(rec["record_sha256"], hashlib.sha256(expected_json.encode("utf-8")).hexdigest())

    def test_single_column_multiple_targets(self):
        csv_text = "DocTitle,File\nAnnual Report,report_2026\n"
        field_map = {
            "DocTitle": [
                {"page_index": 1, "target": "header_title"},
                {"page_index": 2, "target": "footer_title"},
            ]
        }
        plan = plan_csv_merge(csv_text, field_map, "File")
        rec = plan["records"][0]
        self.assertEqual(len(rec["pages"]), 2)
        self.assertEqual(rec["pages"][0]["page_index"], 1)
        self.assertEqual(rec["pages"][0]["operations"][0]["target"], "header_title")
        self.assertEqual(rec["pages"][1]["page_index"], 2)
        self.assertEqual(rec["pages"][1]["operations"][0]["target"], "footer_title")


class TestParserFidelity(unittest.TestCase):
    """Cell value fidelity and preservation tests."""

    def test_preserve_leading_zeros(self):
        csv_text = "Code,Number,File\n00123,00045,card_01\n"
        field_map = {"Code": [{"page_index": 1, "target": "txt_code"}]}
        plan = plan_csv_merge(csv_text, field_map, "File")
        rec = plan["records"][0]
        self.assertEqual(rec["values"]["Code"], "00123")
        self.assertEqual(rec["values"]["Number"], "00045")
        self.assertEqual(rec["pages"][0]["operations"][0]["value"], "00123")

    def test_preserve_leading_zeros_in_filename(self):
        csv_text = "Code,File\n00123,0042\n"
        field_map = {"Code": [{"page_index": 1, "target": "txt_code"}]}
        plan = plan_csv_merge(csv_text, field_map, "File")
        self.assertEqual(plan["records"][0]["filename"], "0042.cdr")

    def test_preserve_empty_strings_and_whitespace(self):
        csv_text = "ColA,ColB,File\n  spaced  ,,file_01\n"
        field_map = {
            "ColA": [{"page_index": 1, "target": "t_a"}],
            "ColB": [{"page_index": 1, "target": "t_b"}],
        }
        plan = plan_csv_merge(csv_text, field_map, "File")
        rec = plan["records"][0]
        self.assertEqual(rec["values"]["ColA"], "  spaced  ")
        self.assertEqual(rec["values"]["ColB"], "")
        self.assertEqual(rec["pages"][0]["operations"][0]["value"], "  spaced  ")
        self.assertEqual(rec["pages"][0]["operations"][1]["value"], "")

    def test_preserve_quoted_newlines(self):
        csv_text = 'Desc,File\n"Line 1\nLine 2\nLine 3",multiline_doc\n'
        field_map = {"Desc": [{"page_index": 1, "target": "txt_desc"}]}
        plan = plan_csv_merge(csv_text, field_map, "File")
        rec = plan["records"][0]
        self.assertEqual(rec["values"]["Desc"], "Line 1\nLine 2\nLine 3")
        self.assertEqual(rec["pages"][0]["operations"][0]["value"], "Line 1\nLine 2\nLine 3")

    def test_preserve_bmp_cjk_characters(self):
        csv_text = "姓名,部门,文件\n张三,地质工程三所,zs_card\n"
        field_map = {
            "姓名": [{"page_index": 1, "target": "txt_name"}],
            "部门": [{"page_index": 1, "target": "txt_dept"}],
        }
        plan = plan_csv_merge(csv_text, field_map, "文件")
        rec = plan["records"][0]
        self.assertEqual(rec["values"]["姓名"], "张三")
        self.assertEqual(rec["values"]["部门"], "地质工程三所")
        # Ensure record hash uses UTF-8 without unicode escape sequences
        expected_json = json.dumps(
            {"姓名": "张三", "部门": "地质工程三所", "文件": "zs_card"},
            ensure_ascii=False,
            separators=(",", ":"),
        )
        self.assertEqual(rec["record_sha256"], hashlib.sha256(expected_json.encode("utf-8")).hexdigest())

    def test_leading_utf8_bom_handling(self):
        raw_csv = "\ufeffName,Score,File\nAlice,98,alice\n"
        field_map = {"Name": [{"page_index": 1, "target": "txt_name"}]}
        plan = plan_csv_merge(raw_csv, field_map, "File")
        # Header should not contain the BOM character
        self.assertEqual(plan["columns"], ["Name", "Score", "File"])
        # source_sha256 must reflect the exact raw input bytes including BOM
        expected_src_sha = hashlib.sha256(raw_csv.encode("utf-8")).hexdigest()
        self.assertEqual(plan["source_sha256"], expected_src_sha)


class TestEmptyLinesAndMalformedRows(unittest.TestCase):
    """Empty lines, row length checks, and CSV structure rules."""

    def test_ignore_genuinely_empty_csv_lines(self):
        csv_text = "\n\nName,File\n\nAlice,f1\n\n\nBob,f2\n\n"
        field_map = {"Name": [{"page_index": 1, "target": "txt_name"}]}
        plan = plan_csv_merge(csv_text, field_map, "File")
        self.assertEqual(len(plan["records"]), 2)
        self.assertEqual(plan["records"][0]["row_number"], 1)
        self.assertEqual(plan["records"][1]["row_number"], 2)

    def test_records_with_empty_fields_not_ignored(self):
        csv_text = "Name,Title,File\n,Engineer,f1\n"
        field_map = {"Title": [{"page_index": 1, "target": "txt_title"}]}
        plan = plan_csv_merge(csv_text, field_map, "File")
        self.assertEqual(len(plan["records"]), 1)
        self.assertEqual(plan["records"][0]["values"]["Name"], "")

    def test_malformed_row_column_count_too_few(self):
        csv_text = "Col1,Col2,File\nval1,f1\n"
        field_map = {"Col1": [{"page_index": 1, "target": "t1"}]}
        with self.assertRaises(DataMergeError):
            plan_csv_merge(csv_text, field_map, "File")

    def test_malformed_row_column_count_too_many(self):
        csv_text = "Col1,Col2,File\nval1,val2,f1,extra_val\n"
        field_map = {"Col1": [{"page_index": 1, "target": "t1"}]}
        with self.assertRaises(DataMergeError):
            plan_csv_merge(csv_text, field_map, "File")

    def test_empty_csv_text_rejected(self):
        with self.assertRaises(DataMergeError):
            plan_csv_merge("", {"Col1": [{"page_index": 1, "target": "t1"}]}, "File")

    def test_csv_with_only_newlines_rejected(self):
        with self.assertRaises(DataMergeError):
            plan_csv_merge("\n\n\n", {"Col1": [{"page_index": 1, "target": "t1"}]}, "File")


class TestHeaderValidation(unittest.TestCase):
    """Header integrity and mapping presence validation."""

    def test_empty_header_column_rejected(self):
        csv_text = "Name,,File\nAlice,Data,f1\n"
        field_map = {"Name": [{"page_index": 1, "target": "t1"}]}
        with self.assertRaises(DataMergeError):
            plan_csv_merge(csv_text, field_map, "File")

    def test_whitespace_header_column_rejected(self):
        csv_text = "Name,   ,File\nAlice,Data,f1\n"
        field_map = {"Name": [{"page_index": 1, "target": "t1"}]}
        with self.assertRaises(DataMergeError):
            plan_csv_merge(csv_text, field_map, "File")

    def test_duplicate_headers_rejected(self):
        csv_text = "Name,Title,Name,File\nAlice,Dev,Alice,f1\n"
        field_map = {"Name": [{"page_index": 1, "target": "t1"}]}
        with self.assertRaises(DataMergeError):
            plan_csv_merge(csv_text, field_map, "File")

    def test_missing_filename_column_rejected(self):
        csv_text = "Name,Title\nAlice,Dev\n"
        field_map = {"Name": [{"page_index": 1, "target": "t1"}]}
        with self.assertRaises(DataMergeError):
            plan_csv_merge(csv_text, field_map, "TargetFile")

    def test_missing_field_map_column_rejected(self):
        csv_text = "Name,File\nAlice,f1\n"
        field_map = {"NonExistentCol": [{"page_index": 1, "target": "t1"}]}
        with self.assertRaises(DataMergeError):
            plan_csv_merge(csv_text, field_map, "File")


class TestFieldMapValidation(unittest.TestCase):
    """Field mapping structure, types, constraints, and limits."""

    def test_empty_field_map_rejected(self):
        csv_text = "Name,File\nAlice,f1\n"
        with self.assertRaises(DataMergeError):
            plan_csv_merge(csv_text, {}, "File")

    def test_non_dict_field_map_rejected(self):
        csv_text = "Name,File\nAlice,f1\n"
        with self.assertRaises(DataMergeError):
            plan_csv_merge(csv_text, ["Name"], "File")  # type: ignore

    def test_target_missing_keys_rejected(self):
        csv_text = "Name,File\nAlice,f1\n"
        field_map = {"Name": [{"page_index": 1}]}
        with self.assertRaises(DataMergeError):
            plan_csv_merge(csv_text, field_map, "File")  # type: ignore

    def test_target_extra_keys_rejected(self):
        csv_text = "Name,File\nAlice,f1\n"
        field_map = {"Name": [{"page_index": 1, "target": "t1", "extra": 42}]}
        with self.assertRaises(DataMergeError):
            plan_csv_merge(csv_text, field_map, "File")

    def test_bool_page_index_rejected(self):
        csv_text = "Name,File\nAlice,f1\n"
        field_map = {"Name": [{"page_index": True, "target": "t1"}]}
        with self.assertRaises(DataMergeError):
            plan_csv_merge(csv_text, field_map, "File")

    def test_non_positive_page_index_rejected(self):
        csv_text = "Name,File\nAlice,f1\n"
        for bad_p in (0, -1, -99):
            field_map = {"Name": [{"page_index": bad_p, "target": "t1"}]}
            with self.assertRaises(DataMergeError):
                plan_csv_merge(csv_text, field_map, "File")

    def test_blank_target_name_rejected(self):
        csv_text = "Name,File\nAlice,f1\n"
        for bad_target in ("", "   "):
            field_map = {"Name": [{"page_index": 1, "target": bad_target}]}
            with self.assertRaises(DataMergeError):
                plan_csv_merge(csv_text, field_map, "File")

    def test_duplicate_target_in_same_column_rejected(self):
        csv_text = "Name,File\nAlice,f1\n"
        field_map = {
            "Name": [
                {"page_index": 1, "target": "txt_dup"},
                {"page_index": 1, "target": "txt_dup"},
            ]
        }
        with self.assertRaises(DataMergeError):
            plan_csv_merge(csv_text, field_map, "File")

    def test_duplicate_target_across_columns_rejected(self):
        csv_text = "ColA,ColB,File\n1,2,f1\n"
        field_map = {
            "ColA": [{"page_index": 1, "target": "txt_shared"}],
            "ColB": [{"page_index": 1, "target": "txt_shared"}],
        }
        with self.assertRaises(DataMergeError):
            plan_csv_merge(csv_text, field_map, "File")

    def test_batch_limit_exceeded_rejected(self):
        csv_text = "Col1,File\nval,f1\n"
        # Create 251 targets on page 1
        targets = [{"page_index": 1, "target": f"t_{i}"} for i in range(251)]
        field_map = {"Col1": targets}
        with self.assertRaises(DataMergeError):
            plan_csv_merge(csv_text, field_map, "File")


class TestFilenameValidation(unittest.TestCase):
    """Filename security rules, reserved devices, and normalization."""

    def _run_with_filename(self, filename_val: str):
        csv_text = f"Name,File\nAlice,{filename_val}\n"
        field_map = {"Name": [{"page_index": 1, "target": "t1"}]}
        return plan_csv_merge(csv_text, field_map, "File")

    def test_empty_or_blank_filename_rejected(self):
        for bad_name in ("", "   "):
            with self.assertRaises(DataMergeError):
                self._run_with_filename(bad_name)

    def test_path_separators_rejected(self):
        for bad_name in ("sub/file", "sub\\file", "/root", "\\network\\share"):
            with self.assertRaises(DataMergeError):
                self._run_with_filename(bad_name)

    def test_absolute_path_rejected(self):
        for bad_name in ("C:test", "D:\\docs\\out", "E:/out"):
            with self.assertRaises(DataMergeError):
                self._run_with_filename(bad_name)

    def test_path_traversal_rejected(self):
        for bad_name in ("..", "."):
            with self.assertRaises(DataMergeError):
                self._run_with_filename(bad_name)

    def test_windows_forbidden_characters_rejected(self):
        for char in '<>:"/\\|?*':
            with self.assertRaises(DataMergeError):
                self._run_with_filename(f"doc_{char}_test")

    def test_control_characters_rejected(self):
        for ctrl in ("\x00", "\n", "\r", "\t", "\x1f", "\x7f"):
            with self.assertRaises(DataMergeError):
                self._run_with_filename(f"doc{ctrl}test")

    def test_reserved_windows_device_names_rejected(self):
        reserved = [
            "CON", "con.cdr", "PRN", "prn.cdr", "AUX", "aux.cdr", "NUL", "nul.cdr",
            "COM1", "com1.cdr", "COM9", "com9.cdr", "LPT1", "lpt1.cdr", "LPT9", "lpt9.cdr",
            "con.tar.cdr", "nul.backup",
        ]
        for name in reserved:
            with self.assertRaises(DataMergeError):
                self._run_with_filename(name)

    def test_trailing_period_or_space_rejected(self):
        for bad_name in ("file.", "file ", "file. .cdr", "file..cdr", "file.cdr "):
            with self.assertRaises(DataMergeError):
                self._run_with_filename(bad_name)

    def test_multiple_cdr_extensions_rejected(self):
        for bad_name in ("doc.cdr.cdr", "doc.CDR.cdr", "doc.cdr.CDR"):
            with self.assertRaises(DataMergeError):
                self._run_with_filename(bad_name)

    def test_only_cdr_extension_rejected(self):
        with self.assertRaises(DataMergeError):
            self._run_with_filename(".cdr")

    def test_case_insensitive_duplicate_filenames_rejected(self):
        csv_text = "Name,File\nAlice,output_card\nBob,OUTPUT_CARD.cdr\n"
        field_map = {"Name": [{"page_index": 1, "target": "t1"}]}
        with self.assertRaises(DataMergeError):
            plan_csv_merge(csv_text, field_map, "File")

    def test_allow_cdr_suffix_once(self):
        plan1 = self._run_with_filename("card_item")
        self.assertEqual(plan1["records"][0]["filename"], "card_item.cdr")

        plan2 = self._run_with_filename("card_item.cdr")
        self.assertEqual(plan2["records"][0]["filename"], "card_item.cdr")

        plan3 = self._run_with_filename("card_item.CDR")
        self.assertEqual(plan3["records"][0]["filename"], "card_item.cdr")

    def test_unicode_nfc_normalized_filename(self):
        # 'e' + combining acute accent (decomposed NFD)
        nfd_name = "caf\u0065\u0301"
        plan = self._run_with_filename(nfd_name)
        expected_nfc = "caf\u00e9.cdr"
        self.assertEqual(plan["records"][0]["filename"], expected_nfc)


class TestPageAndOperationOrdering(unittest.TestCase):
    """Ascending page ordering and deterministic field_map operation order."""

    def test_ascending_page_ordering(self):
        csv_text = "A,B,File\n1,2,f1\n"
        field_map = {
            "A": [{"page_index": 3, "target": "t_p3"}],
            "B": [{"page_index": 1, "target": "t_p1"}],
        }
        plan = plan_csv_merge(csv_text, field_map, "File")
        pages = plan["records"][0]["pages"]
        self.assertEqual(len(pages), 2)
        self.assertEqual(pages[0]["page_index"], 1)
        self.assertEqual(pages[1]["page_index"], 3)

    def test_operation_order_follows_field_map_insertion(self):
        csv_text = "FirstCol,SecondCol,File\nval1,val2,f1\n"
        field_map = {
            "SecondCol": [{"page_index": 1, "target": "t_second"}],
            "FirstCol": [{"page_index": 1, "target": "t_first"}],
        }
        plan = plan_csv_merge(csv_text, field_map, "File")
        ops = plan["records"][0]["pages"][0]["operations"]
        self.assertEqual(len(ops), 2)
        self.assertEqual(ops[0]["target"], "t_second")
        self.assertEqual(ops[0]["value"], "val2")
        self.assertEqual(ops[1]["target"], "t_first")
        self.assertEqual(ops[1]["value"], "val1")


class TestRecordHashFidelity(unittest.TestCase):
    """Strict record hash verification."""

    def test_record_hash_matches_manual_json_sha256(self):
        csv_text = "Col1,Col2,File\nval_a,val_b,file_x\n"
        field_map = {"Col1": [{"page_index": 1, "target": "t1"}]}
        plan = plan_csv_merge(csv_text, field_map, "File")
        rec = plan["records"][0]

        expected_dict = {"Col1": "val_a", "Col2": "val_b", "File": "file_x"}
        expected_json = json.dumps(expected_dict, ensure_ascii=False, separators=(",", ":"))
        expected_sha = hashlib.sha256(expected_json.encode("utf-8")).hexdigest()

        self.assertEqual(rec["record_sha256"], expected_sha)


if __name__ == "__main__":
    unittest.main()
