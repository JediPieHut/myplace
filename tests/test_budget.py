"""Run the browser's actual Paycycle engine against fictional data (Node optional)."""
from pathlib import Path
import shutil
import subprocess
import unittest


CORE = Path(__file__).resolve().parents[1] / 'static' / 'paycycle' / 'core.js'


@unittest.skipUnless(shutil.which('node'), 'Node is needed for the Budget engine tests')
class BudgetEngineTests(unittest.TestCase):
    def run_js(self, body):
        code = """
const assert = require('node:assert/strict');
const { webcrypto, randomUUID } = require('node:crypto');
globalThis.crypto = webcrypto;
const P = require(process.argv[1]);
(async () => { BODY })().catch(error => { console.error(error); process.exitCode = 1; });
""".replace('BODY', body)
        result = subprocess.run(['node', '-e', code, str(CORE)], capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_schedule_boundaries_do_not_drift(self):
        self.run_js("""
const monthly = {cadence:'monthly', day:31};
assert.deepEqual(P.cycle(monthly, '2024-02-29'), ['2024-02-29','2024-03-31']);
assert.deepEqual(P.cycle(monthly, '2024-02-28'), ['2024-01-31','2024-02-29']);
assert.deepEqual(P.cycle(monthly, '2025-01-10'), ['2024-12-31','2025-01-31']);
const fortnight = {cadence:'biweekly', anchor:'2025-01-03'};
assert.deepEqual(P.cycle(fortnight, '2025-01-02'), ['2024-12-20','2025-01-03']);
assert.deepEqual(P.cycle(fortnight, '2025-01-17'), ['2025-01-17','2025-01-31']);
""")

    def test_csv_review_and_overlap_preserve_identical_purchases(self):
        self.run_js("""
const schedule = {currency:'EUR'};
const head = 'date,description,amount,currency\\r\\n';
const a = '2025-01-05,"Fictional, Bakery",-6.02,EUR\\r\\n';
const text = '\\ufeff' + head + a + a + '2025-01-06,"Line \\"\\"one\\"\\"\\nLine two",-1,EUR\\r\\n';
const first = await P.review(text, schedule, []);
assert.equal(first.rows.length, 3);
assert.notEqual(first.rows[0].id, first.rows[1].id);
assert.equal(first.rows[2].name, 'Line "one"\\nLine two');
assert.equal(first.rows[0].net, -602);
const again = await P.review(head + a + '2025-01-08,Fictional Market,-2,EUR', schedule, first.rows);
assert.equal(again.duplicates, 1);
assert.equal(again.rows.length, 1);
assert.equal(again.rows[0].name, 'Fictional Market');
assert.equal((await P.review(text, schedule, first.rows)).duplicates, 3);
const partial = await P.review(text, schedule, [first.rows[1]]);
assert.equal(partial.duplicates, 1);
assert.ok(partial.rows.some(row => row.id === first.rows[0].id));
""")

    def test_csv_formats_bad_rows_and_bank_fee(self):
        self.run_js("""
const head = 'Type,Product,Started Date,Completed Date,Description,Amount,Fee,Currency,State,Balance\\n';
const rows = 'CARD,Current,2025-01-01 11:10:00,,Fictional,-10.00,0.50,EUR,COMPLETED,99\\n' +
  'CARD,Current,2025-01-02 11:10:00,,Fictional,-10.00,0,EUR,PENDING,99\\n' +
  'CARD,Current,2025-01-03 11:10:00,,Fictional,-10.00,0,USD,COMPLETED,99\\n';
const preview = await P.review(head+rows, {currency:'EUR'}, []);
assert.equal(preview.rows[0].net,-1050);
assert.equal(preview.skipped,2);
assert.equal((await P.review('date;description;amount\\n2025-01-02;Fictional;-3,01', {currency:'EUR'}, [])).rows[0].net,-301);
await assert.rejects(P.review('date,description,amount\\n2025-02-30,Fake,-1', {currency:'EUR'}, []), /row 2.*date/i);
await assert.rejects(P.review('date,description,amount\\n2025-02-01,"Fake,-1', {currency:'EUR'}, []), /quote/i);
await assert.rejects(P.review('date,description,amount\\n2025-02-01,Fake,1.005', {currency:'EUR'}, []), /row 2.*amount/i);
""")

    def test_rules_respect_manual_categories_and_specificity(self):
        self.run_js("""
const rules = [{type:'contains', pattern:'market', category:'a'}, {type:'starts', pattern:'fictional', category:'b'},
 {type:'starts', pattern:'fictional market', category:'c'}, {type:'exact', pattern:'fictional market #', category:'d'}];
assert.equal(P.categoryOf({name:'  Fictional Market 9234'},rules),'d');
assert.equal(P.categoryOf({name:'Fictional Market East'},rules),'c');
assert.equal(P.categoryOf({name:'Old market'},rules),'a');
assert.equal(P.categoryOf({name:'Fictional Market', category:'manual'},rules),'manual');
assert.equal(P.categoryOf({name:'Fictional Market', category:''},rules),'');
""")

    def test_safe_to_spend_and_like_for_like_comparison(self):
        self.run_js("""
const s = {cadence:'monthly', day:10, income:100000, reserve:5000,
  categories:[{id:'food',kind:'expense',plan:50000},{id:'save',kind:'savings',plan:0},{id:'transfer',kind:'transfer',plan:0}], rules:[],
  rows:[{date:'2025-01-11',net:-1500,category:'food'},{date:'2025-01-12',net:200,category:'food'},
    {date:'2025-01-10',net:-500,category:'save'},{date:'2025-01-10',net:-5000,category:'transfer'},
    {date:'2025-01-10',net:-200},{date:'2025-01-16',net:-20000},
    {date:'2024-12-11',net:-700},{date:'2024-12-25',net:-1900}],
  bills:[{id:'first',name:'Fictional rent',amount:20000,anchor:'2025-01-11',cadence:'monthly',paid:[]},
    {id:'second',name:'Fictional plan',amount:2300,anchor:'2025-01-12',cadence:'weekly',paid:['2025-01-12']}]};
const r=P.summary(s,'2025-01-10','2025-01-15');
assert.equal(r.spending,1500);
assert.equal(r.saved,500);
assert.equal(r.previousSame,700);
assert.equal(r.previousFull,2600);
assert.equal(r.billsDue,29200);
assert.equal(r.safe,63800);
assert.equal(r.daysLeft,26);
assert.equal(r.bills[0].date,'2025-01-11');
assert.equal(P.summary(s,'2024-12-10','2025-01-15').safe,null);
assert.equal(P.summary({...s,income:null},'2025-01-10','2025-01-15').safe,null);
""")

    def test_previous_comparison_stops_at_prior_cycle_end(self):
        self.run_js("""
const s = {cadence:'monthly', day:1, income:10000, reserve:0, categories:[], rules:[], bills:[],
    rows:[{date:'2025-02-28',net:-500},{date:'2025-03-01',net:-900},{date:'2025-03-31',net:100,kind:'income'}]};
const r=P.summary(s,'2025-03-01','2025-03-31');
assert.equal(r.previousSame,500);
assert.equal(r.currentSame,900);
assert.equal(r.comparableDays,28);
assert.equal(P.summary({...s,rows:s.rows.slice(0,2)},'2025-03-01','2025-03-31').comparableDays,1);
""")

    def test_historical_comparison_stops_at_last_transaction_in_selected_cycle(self):
        self.run_js("""
const s = {...P.newSchedule('main'), day:10, rows:[
  {date:'2025-03-10',net:-900},       // Start of selected cycle (inclusive).
  {date:'2025-04-10',net:-100},       // Start of a later cycle (excluded).
  {date:'2025-02-13',net:-1000},
  {date:'2025-03-12',net:100,kind:'income'}, // Day 3, even though it isn't spending.
  {date:'2025-02-12',net:-500},
]};
const r = P.summary(s,'2025-03-10','2025-06-01');
assert.equal(r.latest,'2025-03-12');
assert.equal(r.comparableDays,3);
assert.equal(r.currentSame,900);
assert.equal(r.previousSame,500);
assert.equal(r.previousFull,1500);
const partial = P.summary(s,'2025-03-10','2025-03-11');
assert.equal(partial.latest,'2025-03-10');
assert.equal(partial.comparableDays,1);
""")

    def test_historical_comparison_needs_rows_in_selected_cycle(self):
        self.run_js("""
const s = {...P.newSchedule('main'), rows:[{date:'2025-02-01',net:-500},{date:'2025-04-01',net:-100}]};
const r = P.summary(s,'2025-03-01','2025-05-01');
assert.equal(r.comparableDays,0);
assert.equal(r.currentCount,0);
assert.equal(r.latest,'');
assert.equal(r.previousCount,1);
""")

    def test_legacy_migration_retains_local_entries_without_overwriting_raw_data(self):
        self.run_js("""
const legacy = {payday:11,income:120000,unrelated:{kept:true},categories:[{id:'c',name:'Fictional',plan:8000}],
  entries:[{id:'one',date:'2025-01-11',name:'Fictional Shop',type:'Expense',amount:800,category:'c'},
    {id:'two',date:'2025-01-11',name:'Fictional Rebate',type:'Refund',amount:100,category:'c'},
    {id:'three',date:'2025-01-11',name:'Fictional deposit',type:'Income',amount:1000}]};
const result = P.open(legacy);
assert.equal(result.schedules[0].day,11);
assert.equal(result.schedules[0].income,120000);
assert.equal(result.schedules[0].rows[2].kind,'income');
assert.equal(result.schedules[0].rows[0].net,-800);
assert.equal(result.schedules[0].rows[1].net,100);
assert.equal(legacy.entries[0].amount,800);
assert.throws(() => P.open({paycycle:{version:99}}), /version/i);
const damaged = structuredClone(result);
damaged.schedules[0].bills.push({id:'invalid', name:'Invalid', anchor:'not a date'});
assert.throws(() => P.open({paycycle:damaged}), /damaged/i);
""")

    def test_large_legacy_migration_replaces_only_migrated_keys(self):
        self.run_js("""
const raw = {payday:11, income:120000, categories:[{id:'food',name:'Food',plan:8000}],
  unrelated:{keep:true}, entries:Array.from({length:4000}, (_, i) => ({
    id:String(i).padStart(32,'0'), name:'Fictional purchase '.padEnd(53,'x'),
    date:i === 0 ? '1900-01-01' : '2025-01-11', type:'Expense', amount:800, category:'food',
  }))};
const byteSize = data => Buffer.byteLength(JSON.stringify(data));
assert.ok(byteSize(raw) > 600000 && byteSize(raw) < 1024*1024);
const next = P.open(raw);
assert.equal(next.schedules[0].rows.length, raw.entries.length);
assert.equal(next.schedules[0].rows[0].date, '1900-01-01');
assert.deepEqual(P.cycle(next.schedules[0], '1900-01-01'), ['1899-12-11','1900-01-11']);
next.schedules[0].reserve = 123;
assert.ok(byteSize({...raw, paycycle:next}) > 1024*1024);
const saved = P.saveData(raw, next);
assert.ok(byteSize(saved) < 1024*1024);
assert.deepEqual(saved, { unrelated:raw.unrelated, paycycle:next });
assert.deepEqual(P.open(JSON.parse(JSON.stringify(saved))), next);
assert.equal(raw.entries.length, 4000);
// Current-format stores may contain names that only meant legacy fields before migration.
assert.deepEqual(P.saveData({...saved, entries:['unrelated']}, next).entries, ['unrelated']);
""")

    def test_legacy_migration_rejects_malformed_rows_instead_of_dropping_them(self):
        self.run_js("""
const good = {id:'good',name:'Fictional',date:'1900-01-01',type:'Expense',amount:100};
for (const bad of [null, {...good, date:'1900-02-29'}, {...good, date:'2025-04-31'},
  {...good, date:'2025-01-01T00:00:00Z'}, {...good, type:'Unknown'}, {...good, amount:0}]) {
  assert.throws(() => P.open({entries:[good, bad]}), /legacy.*entry 2.*nothing was changed/i);
}
assert.throws(() => P.open({entries:{broken:true}}), /legacy.*entries.*nothing was changed/i);
""")
