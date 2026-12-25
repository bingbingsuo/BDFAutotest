#!/usr/bin/env python3
"""autotest-baseline.py — BDF Autotest 基线存档与三标准比对（合并流程 v1）

用法:
  autotest-baseline.py save <report.json>    # master 合并后：从报告存基线
  autotest-baseline.py diff <report.json>    # 合并请求分支预演后：与基线三标准比对

对齐标准（全部满足才算通过）:
  1. 测试总数不减（新增测试为加分项）
  2. 原通过项不得转失败（含测试消失）——任何一条即视为引入错误
  3. 已知失败清单不扩大

报告格式自适应（两代 format 都支持）:
  - 全量格式: tests[] 含全部测试（每项有 success 字段）
  - imp20214 格式: tests[] 只含失败项（success 全 False），通过数在 summary.passed
"""
import json, sys, os, time

# 基线与脚本同目录（imp20216: ~/work/bdf/BDFAutotest/；imp20214: ~/work/BDFAutotest/）
BASELINE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'master-baseline.json')

def load(report_path):
    with open(report_path) as f:
        return json.load(f)

def parse_report(d):
    """返回 (total, {name: details}, failed_names)"""
    tests = d.get('tests', [])
    has_pass = any(t.get('success') for t in tests)
    if has_pass:
        # 全量格式
        tm = {t['name']: t for t in tests if 'name' in t}
        fails = {n for n, t in tm.items() if not t.get('success')}
        return len(tm), tm, fails
    # imp20214 格式：失败项列表 + summary 计数
    summary = d.get('summary') or {}
    total = summary.get('total_tests', summary.get('total'))
    if total is None:
        total = summary.get('passed', 0) + summary.get('failed', 0)
    fails_d = {t['name']: t for t in tests if 'name' in t}
    return total, fails_d, set(fails_d)

def save(report_path):
    d = load(report_path)
    total, tm, fails = parse_report(d)
    n_fail = len(fails)
    # 硬校验（SOP §6.2）：master 基线源报告必须来自 master 树。
    # 判据：条目 command 路径含 /work/bdf-pkg-master/ 才是 master 树；
    # 含 /work/bdf-pkg-full/（worktree 根为 dev 树）→ 拒存。
    # 注：master 安装路径 build/bdf-pkg-full/… 同时含两个串，以 worktree 根为准。
    cmds = [t.get('command', [''])[0] if isinstance(t.get('command'), list) else str(t.get('command', ''))
            for t in tm.values()]
    cmds = [c for c in cmds if c]
    if cmds:
        has_master = any('/work/bdf-pkg-master/' in c for c in cmds)
        has_dev = any('/work/bdf-pkg-full/' in c and '/work/bdf-pkg-master/' not in c for c in cmds)
        if has_dev and not has_master:
            print("❌ 拒存：报告条目 command 指向 dev 树（/work/bdf-pkg-full/），master 基线只能存自 master 树报告（reports-imp20214-master/）。详见值守SOP §6.2。")
            sys.exit(2)
        if not has_master:
            print("⚠ 无法确认报告来自 master 树（command 无 /work/bdf-pkg-master/ 标记）——确认来源后重试或人工核对此基线。")
    else:
        print("⚠ 全绿报告，无失败条目可溯源 command——确认来源为 master 树全量报告。")
    baseline = {
        'baseline_of': 'master',
        'report_format': 'failed-only' if all(not t.get('success') for t in d.get('tests', [{'success': True}])) else 'full',
        'source_report': os.path.abspath(report_path),  # 全路径：防 dev/master 报告混淆
        'source_timestamp': d.get('timestamp'),
        'saved_at': time.strftime('%Y-%m-%d %H:%M:%S'),
        'total': total,
        'tests': tm,
    }
    with open(BASELINE, 'w') as f:
        if os.path.exists(BASELINE):
            try:
                old_total = json.load(open(BASELINE)).get('total')
                if old_total not in (None, total):
                    print(f"⚠ 基线 total 变化: {old_total} → {total}（确认测试集真实变化，非拿错另一条线的报告）")
            except Exception:
                pass
        json.dump(baseline, f, ensure_ascii=False, indent=1)
    print(f"✓ 基线已存: {BASELINE}")
    print(f"  来源: {d.get('timestamp')} | 测试 {total} 项 | 通过 {total-n_fail} | 失败 {n_fail}")
    if fails:
        print(f"  已知失败清单 ({n_fail}): {', '.join(sorted(fails))}")

def diff(report_path):
    d = load(report_path)
    if not os.path.exists(BASELINE):
        print(f"❌ 基线不存在: {BASELINE}（先在 master 合并后执行 save）")
        sys.exit(2)
    b = json.load(open(BASELINE))
    bt = b.get('tests', {})
    b_full = any(t.get('success') for t in bt.values())
    base_fails = {n for n, t in bt.items() if not t.get('success')} if b_full else set(bt)
    ntotal, ntm, new_fails = parse_report(d)
    issues = []
    # 标准1: 总数不减
    if ntotal is not None and ntotal < b.get('total', 0):
        issues.append(f"标准1失败: 测试总数减少 {b.get('total')} → {ntotal}")
    if b_full:
        # 基线是全量格式：可逐项核对消失与转失败
        for name in bt:
            if name not in ntm:
                issues.append(f"标准2失败: 测试消失（基线中存在）: {name}")
        for name in base_fails & set(ntm):
            comp = ((ntm[name].get('comparison') or {}).get('differences') or '')[:150]
            # 全量基线里该项基线就是失败的，不算转失败
            if bt.get(name, {}).get('success'):
                issues.append(f"标准2失败: 原通过转失败: {name}\n    {comp}")
    # 标准2/3: 失败集合不得扩大（failed-only 格式的主要判据）
    expanded = new_fails - base_fails
    if expanded:
        for name in sorted(expanded):
            comp = ((ntm[name].get('comparison') or {}).get('differences') or '')[:150]
            issues.append(f"标准2/3失败: 新增失败（基线通过项转失败）: {name}\n    {comp}")
    # 输出
    print(f"基线: {b.get('total')}项（失败 {len(base_fails)}）| 新结果: {ntotal}项（失败 {len(new_fails)}）")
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
