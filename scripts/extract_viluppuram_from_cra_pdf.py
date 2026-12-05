"""Extract the Viluppuram rows from the official CRA revenue-village PDF.

    pip install pdfplumber
    # download https://www.cra.tn.gov.in/tn_gvillages.pdf in your browser, save it next to manage.py
    python scripts/extract_viluppuram_from_cra_pdf.py tn_gvillages.pdf geo/data/viluppuram_villages.csv

The PDF table has the columns  S.No | District | Division | Taluk | Firka | Village
with District/Division/Taluk/Firka only printed on the first row of each group
(merged cells), so they are carried forward.  Output columns:
revenue_division,taluk,village  (what `manage.py seed_viluppuram` reads).

Always eyeball the printed per-taluk counts - the script keeps only what the PDF says.
"""
import csv
import re
import sys
from collections import Counter

import pdfplumber

TARGET = ('viluppuram', 'villupuram')


def norm(text):
    return re.sub(r'\s+', ' ', (text or '').replace('\n', ' ')).strip()


def main(pdf_path, out_path):
    district = division = taluk = firka = ''
    out = []
    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages:
            for table in page.extract_tables():
                for row in table:
                    cells = [norm(c) for c in row]
                    if len(cells) < 6:
                        continue
                    _, d, dv, tk, fk, vil = cells[:6]
                    if d:
                        district = d
                    if dv:
                        division = dv
                    if tk:
                        taluk = tk
                    if fk:
                        firka = fk
                    if not vil or vil.lower() in ('village', 'villages', 'revenue village'):
                        continue
                    if re.sub(r'[^a-z]', '', district.lower()) in TARGET:
                        out.append((division, taluk, vil))
    if not out:
        sys.exit('No Viluppuram rows found - open the PDF and check the column layout / district spelling.')
    with open(out_path, 'w', newline='', encoding='utf-8') as fh:
        w = csv.writer(fh)
        w.writerow(['revenue_division', 'taluk', 'village'])
        w.writerows(out)
    print(f'Wrote {len(out)} rows to {out_path}')
    for (dv, tk), n in sorted(Counter((dv, tk) for dv, tk, _ in out).items()):
        print(f'  {dv:<14} {tk:<20} {n}')


if __name__ == '__main__':
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(*sys.argv[1:])
