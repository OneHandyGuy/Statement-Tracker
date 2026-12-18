"""Builds a small workbook laid out like the monthly tabs (col A name, col B card, col C amount) for testing the importer."""
import sys
import openpyxl

LAYOUT = [  # (A, B, C) ; C may be a number, a formula string or None; headers have only A
    ("House", None, None), ("Mortgage", None, "=651.87*2"), ("HELOC", None, 335.48), ("House Total", None, "=SUM(C2:C3)"),
    ("Utilities", None, None), ("House Taxes", "Scotia", 394.27), ("Gas", "Bank Account", 65.33), ("Power", "Bank Account", None),
    ("Water/Sewer/Garbage", "Scotia", 120.18), ("Telus Mobility", "Bank Account", 251.74), ("Utilities Total", None, "=SUM(C6:C10)"),
    ("Groceries", None, None), ("Save-on", "Scotia", "=324.27+13.59"), ("Hello Fresh", "Scotia", 284.79), ("Costco", "CIBC Costco", 76.89),
    ("Groceries Total", None, "=SUM(C13:C15)"),
    ("Restaurant", None, None), ("Take-Out", "Scotia", 44.67), ("Take-Out", "Simplii", 675.64), ("Restaurant Total", None, "=SUM(C18:C19)"),
    ("Savings", None, None), ("Steph", None, 618.91), ("Kirk", None, None), ("Savings Total", None, "=SUM(C22:C23)"),
    ("Cats", None, None), ("Food", "Scotia", 32.29), ("Vet", "Scotia", 9729.03), ("Cats Total", None, "=SUM(C26:C27)"),
    ("Miscellenious", None, None), ("Golf", "Scotia", "=176.56+157.48"), ("Winners", "Scotia", "=129.1-52.49"), ("Laptop", "ATB", 3244.8),
    ("Miscellenious Total", None, "=SUM(C30:C32)"),
    ("Money Back", None, None), ("Spread", "Scotia", 0.08), ("Angela", "Utilities", 10), ("Colleen", "Miscellenious", 58.75),
    ("Money Back Total", None, "=SUM(C35:C37)"),
]


def build(path):
    wb = openpyxl.Workbook()
    wb.active.title = "Summary"
    for name in ("September 2026", "October 2026"):
        ws = wb.create_sheet(name)
        for i, (a, b, c) in enumerate(LAYOUT, start=1):
            ws.cell(i, 1, a)
            if b: ws.cell(i, 2, b)
            if c is not None: ws.cell(i, 3, c)
        ws["E2"] = "Income"; ws["F4"] = "=1+1"      # side panel that must be ignored
    wb.save(path)


if __name__ == "__main__":
    build(sys.argv[1])
