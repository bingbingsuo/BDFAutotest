#!/usr/bin/env python3
"""autotest-baseline.py — BDF Autotest 基线存档与三标准比对（合并流程 v1）

用法:
  autotest-baseline.py save <report.json>    # master 合并后：从报告存基线
  autotest-baseline.py diff <report.json>    # PR 分支预演后：与基线三标准比对

对齐标准（全部满足才算通过）:
  1. 测试总数不减（新增测试为加分项）
  2. 原通过项不得转失败（含测试消失）——任何一条即视为引入错误
  3. 已知失败清单不扩大
"""
import json, sys, os, time

BASELINE = os.path.expanduser('~/work/bdf/BDFAutotest/master-baseline.json')

def load(report_path):
    with open(report_path) as f:
        return json.load(f)

def tests_map(d):
    return {t['name']: t for t in d.get('tests', []) if 'name' in t}

def save(report_path):
    d = load(report_path)
    tm = tests_map(d)
    baseline = {
        'baseline_of': 'master',
        'source_report': os.path.basename(report_path),
        'source_timestamp': d.get('timestamp'),
        'saved_at': time.strftime('%Y-%m-%d %H:%M:%S'),
        'total': len(tm),
        'tests': tm,
    }
    with open(BASELINE, 'w') as f:
        json.dump(baseline, f, ensure_ascii=False, indent=1)
    fails = sorted(n for n, t in tm.items() if not t.get('success'))
    print(f"✓ 基线已存: {BASELINE}")
    print(f"  来源: {d.get('timestamp')} | 测试 {len(tm)} 项 | 通过 {len(tm)-len(fails)} | 失败 {len(fails)}")
    if fails:
        print(f"  已知失败清单: {', '.join(fails)}")

def diff(report_path):
    d = load(report_path)
    if not os.path.exists(BASELINE):
        print(f"❌ 基线不存在: {BASELINE}（先在 master 合并后执行 save）")
        sys.exit(2)
    b = json.load(open(BASELINE))
    bt = b.get('tests', {})
    nt = tests_map(d)
    issues = []
    # 标准1: 总数不减
    if len(nt) < b.get('total', 0):
        issues.append(f"标准1失败: 测试总数减少 {b.get('total')} → {len(nt)}")
    # 标准2: 原通过项不得转失败（含消失）
    for name, old in bt.items():
        if name not in nt:
            issues.append(f"标准2失败: 测试消失（基线中存在）: {name}")
        elif old.get('success') and not nt[name].get('success'):
            comp = (nt[name].get('comparison') or {}).get('differences', '')[:150]
            issues.append(f"标准2失败: 原通过转失败: {name}\n    {comp}")
    # 标准3: 已知失败清单不扩大
    base_fails = {n for n, t in bt.items() if not t.get('success')}
    new_fails = {n for n, t in nt.items() if not t.get('success')}
    expanded = new_fails - base_fails
    if expanded:
        issues.append(f"标准3失败: 新增失败（基线之外）: {', '.join(sorted(expanded))}")
    # 输出
    print(f"基线: {b.get('total')}项（通过 {b.get('total')-len(base_fails)}）| 新结果: {len(nt)}项（通过 {len(nt)-len(new_fails)}）")
    if issues:
        print("❌ 未对齐:")
        for i in issues:
            print("  " + i)
        sys.exit(1)
    else:
        print("✅ 基线对齐（三标准全部通过）")
        fixed = sorted(base_fails - new_fails)
        print(f"  修复加分项: {', '.join(fixed) if fixed else '无'}")

if __name__ == '__main__':
    if len(sys.argv) < 3 or sys.argv[1] not in ('save', 'diff'):
        print(__doc__)
        sys.exit(2)
    (save if sys.argv[1] == 'save' else diff)(sys.argv[2])
