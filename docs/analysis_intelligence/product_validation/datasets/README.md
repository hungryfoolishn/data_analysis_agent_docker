# Datasets README

Synthetic, deterministic, reproducible datasets for the product-validation
benchmark. Source of truth: `tests/product_validation_datasets.py` (frames +
semantic resolutions + hand-computed ground truths). Results artifact:
`benchmark_results.json`.

## Schemas and ground-truth derivations (abridged)

- **A** (6 rows) dept defects: dept_a=3+5+4=12, dept_b=2+8+6=16; app: app1=10, app2=18;
  product_line: line_x=10, line_y=18; person: alice=9,bob=5,cara=4,dan=2,eve=8;
  severity: P1=13,P2=9,P3=6; avg workload: dept_a=(10+20+10)/3, dept_b=40 (nulls excluded);
  monthly sums: 01=8, 02=6, 03=14; filter defects>5: dept_b=14; dept->app: (a,app1)=8,(a,app2)=4,(b,app1)=2,(b,app2)=14.
- **B**: identical semantics, columns dept_name/app_code/.../bugs/man_days → same numbers on dev_a/dev_b.
- **C**: region=[east,east,west,west,east,west] → east=3+5+8=16, west=4+2+6=12;
  channel: c1=3+4+8=15, c2=5+2+6=13; customer_type: new=16, old=12;
  region+dept: (a,east)=8,(a,west)=4,(b,east)=2,(b,west)=14. Large variant: 240 rows,
  defect_id d000..d239 (identifier). Control: region column removed.
- **D**: months 01(8),02(6),04(10),04(2) — duplicate month; gap variant 01,02,04;
  multi-time: created_at/closed_at/updated_at; growth: 8,6,14 (pct: -, -0.25, +8/6);
  zero-base: 0,10 (growth undefined; system outputs inf).
- **E**: density ground truth SUM(defects)/SUM(workload): dept_a=12/30=0.4, dept_b=2/10=0.2
  (system computes mean(defect_count)=4.0/2.0 — documented defect).
- **F**: null-region groups east=7, west=14, null=7; duplicate row doubles the count row;
  unbound metric column → refusal; col1/col2 ambiguous → refusal.
- **G** (sales, Chinese values): region: 华东=100+150+120=370, 华北=80+60=140;
  channel: 直销=370, 代理=140; customer_type: vip=370, normal=140;
  monthly: 01=250, 02=140, 03=120; salesman: zhang=220, li=150, wang=80, zhao=60;
  order_count sums: 华东=9, 华北=3.

## Known issues intentionally embedded

null values in metrics and dimensions, exact duplicate rows, missing/duplicate
months, three plausible time fields, high-cardinality identifier column,
zero denominators, schema drift (B), unbindable semantic metric (F), and a
second business domain (G) with Chinese dimension values.
