#!/usr/bin/env python3
"""
Analyze Live Test Results
=========================
Phân tích kết quả test từ stdout/stderr của run_live_test.py
và ghi báo cáo đẹp vào log5.md

Usage:
    # Chạy test và lưu output
    sudo -E .venv/bin/python3 tests/run_live_test.py 2>&1 | tee test_output.txt

    # Phân tích kết quả
    python3 tests/analyze_results.py test_output.txt

    # Hoặc chạy và phân tích trực tiếp
    sudo -E .venv/bin/python3 tests/run_live_test.py 2>&1 | python3 tests/analyze_results.py -
"""

import sys
import re
import json
import argparse
from pathlib import Path
from datetime import datetime
from dataclasses import dataclass, field
from typing import List, Dict, Optional, Any


@dataclass
class TestCase:
    name: str
    status: str  # PASS, FAIL, SKIP
    details: str = ""
    duration: float = 0.0


@dataclass
class TopologyPhase:
    name: str
    status: str  # STARTED, COMPLETED, FAILED
    duration: float = 0.0
    details: List[str] = field(default_factory=list)


@dataclass
class NetworkMetrics:
    paths_up: int = 0
    total_paths: int = 0
    mpls_rtt: float = 0.0
    fiveg_rtt: float = 0.0
    inet_rtt: float = 0.0
    proactive_enabled: bool = False


@dataclass
class LSTMPredictions:
    total_entries: int = 0
    pre_congestion_flags: int = 0
    mpls_avg_pred: float = 0.0
    fiveg_avg_pred: float = 0.0
    inet_avg_pred: float = 0.0


@dataclass
class SteeringEvents:
    proactive_steers: int = 0
    failovers: int = 0
    events: List[Dict] = field(default_factory=list)


@dataclass
class TestRunReport:
    timestamp: str = ""
    duration: float = 0.0
    topology_phases: List[TopologyPhase] = field(default_factory=list)
    network_metrics: NetworkMetrics = field(default_factory=NetworkMetrics)
    lstm_predictions: LSTMPredictions = field(default_factory=LSTMPredictions)
    steering_events: SteeringEvents = field(default_factory=SteeringEvents)
    test_cases: List[TestCase] = field(default_factory=list)
    overall_status: str = "UNKNOWN"
    summary: str = ""


def parse_topology_output(lines: List[str]) -> List[TopologyPhase]:
    """Parse topology build phases from output"""
    phases = []
    current_phase = None

    phase_patterns = [
        (r'\[PHASE\s+(\d+)\]', 'Phase'),
        (r'\[NET\]', 'Network'),
        (r'\[WAN\]', 'WAN'),
        (r'\[SDWAN\]', 'SD-WAN'),
        (r'\[DAEMON\]', 'Daemon'),
    ]

    for line in lines:
        # Detect phase start
        for pattern, prefix in phase_patterns:
            match = re.search(pattern, line)
            if match:
                phase_num = match.group(1) if match.groups() else ''
                name = f"{prefix} {phase_num}".strip()

                if current_phase:
                    phases.append(current_phase)

                current_phase = TopologyPhase(
                    name=name,
                    status="STARTED",
                    details=[line.strip()]
                )
                break

        # Add detail to current phase
        if current_phase:
            if any(kw in line for kw in ['✓', '✗', 'active', 'started', 'configured', 'Error', 'FAILED']):
                current_phase.details.append(line.strip())
                if 'active' in line or 'started' in line or 'configured' in line or '✓' in line:
                    current_phase.status = "COMPLETED"
                elif 'Error' in line or 'FAILED' in line or '✗' in line:
                    current_phase.status = "FAILED"

    if current_phase:
        phases.append(current_phase)

    return phases


def parse_network_metrics(lines: List[str]) -> NetworkMetrics:
    """Extract network metrics from output"""
    metrics = NetworkMetrics()

    for line in lines:
        # Path health
        if 'API healthy' in line or 'paths up' in line:
            match = re.search(r'(\d+)\s+paths?\s+up', line, re.IGNORECASE)
            if match:
                metrics.paths_up = int(match.group(1))

        # Proactive status
        if 'proactive' in line.lower() and ('true' in line.lower() or 'false' in line.lower()):
            metrics.proactive_enabled = 'true' in line.lower()

        # RTT values
        rtt_patterns = {
            'mpls_rtt': r'MPLS.*?(\d+\.?\d*)\s*ms',
            'fiveg_rtt': r'(?:FIVEG|5G).*?(\d+\.?\d*)\s*ms',
            'inet_rtt': r'INET.*?(\d+\.?\d*)\s*ms',
        }

        for attr, pattern in rtt_patterns.items():
            match = re.search(pattern, line, re.IGNORECASE)
            if match and getattr(metrics, attr) == 0:
                setattr(metrics, attr, float(match.group(1)))

    return metrics


def parse_lstm_predictions(lines: List[str]) -> LSTMPredictions:
    """Extract LSTM prediction statistics"""
    preds = LSTMPredictions()

    # JSONL log entries
    for line in lines:
        if 'JSONL log exists' in line or 'log entries' in line:
            match = re.search(r'(\d+)\s+entr', line)
            if match:
                preds.total_entries = int(match.group(1))

        if 'PRE-CONGESTION' in line and 'flag' in line.lower():
            match = re.search(r'flags?\s*[=:]\s*(\d+)', line, re.IGNORECASE)
            if match:
                preds.pre_congestion_flags = int(match.group(1))

        # Average predictions per path
        for path, attr in [('MPLS', 'mpls_avg_pred'), ('5G', 'fiveg_avg_pred'),
                           ('FIVEG', 'fiveg_avg_pred'), ('INET', 'inet_avg_pred')]:
            if path in line and 'pred' in line.lower() and 'avg' in line.lower():
                match = re.search(r'(\d+\.?\d*)%', line)
                if match:
                    setattr(preds, attr, float(match.group(1)) / 100)

    return preds


def parse_steering_events(lines: List[str]) -> SteeringEvents:
    """Extract steering events from output"""
    events = SteeringEvents()

    for line in lines:
        if 'PROACTIVE_STEER' in line:
            events.proactive_steers += 1
            events.events.append({
                'type': 'PROACTIVE_STEER',
                'line': line.strip()
            })
        elif 'FAILOVER' in line and 'REACTIVE' not in line.upper():
            events.failovers += 1
            events.events.append({
                'type': 'FAILOVER',
                'line': line.strip()
            })

    return events


def parse_test_cases(lines: List[str]) -> List[TestCase]:
    """Parse individual test cases from output"""
    test_cases = []
    in_summary = False

    for line in lines:
        if 'TEST SUMMARY' in line:
            in_summary = True
            continue

        if in_summary:
            if 'Overall:' in line:
                break

            # Match PASS/FAIL lines
            match = re.search(r'(PASS|FAIL|SKIP)\s+(.+)', line)
            if match:
                status = match.group(1)
                name = match.group(2).strip()
                test_cases.append(TestCase(name=name, status=status))

    return test_cases


def strip_ansi(text: str) -> str:
    """Remove ANSI escape codes and problematic unicode surrogates"""
    ansi_escape = re.compile(r'\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])')
    text = ansi_escape.sub('', text)
    # Replace emojis with ASCII equivalents to avoid surrogate issues
    emoji_map = {
        '✅': '[OK]', '❌': '[FAIL]', '⚠️': '[WARN]', 'ℹ️': '[INFO]',
        '▶': '>', '◀': '<', '🧪': '[TEST]', '🏗️': '[BUILD]', '🌐': '[NET]',
        '🧠': '[AI]', '🔀': '[STEER]', '📋': '[LIST]', '✅': '[OK]',
        '🎉': '[DONE]', '🚀': '[GO]', '⏱️': '[TIME]', '🛡️': '[SAFE]',
    }
    for emoji, repl in emoji_map.items():
        text = text.replace(emoji, repl)
    return text


def safe_write(path: Path, content: str):
    """Write file with safe encoding"""
    path.write_text(content.encode('utf-8', errors='replace').decode('utf-8'), encoding='utf-8')


def parse_output(content: str) -> TestRunReport:
    """Main parser for test output"""
    # Strip ANSI codes for better parsing
    clean_content = strip_ansi(content)
    lines = clean_content.split('\n')
    report = TestRunReport()
    report.timestamp = datetime.now().isoformat()

    # Parse all sections
    report.topology_phases = parse_topology_output(lines)
    report.network_metrics = parse_network_metrics(lines)
    report.lstm_predictions = parse_lstm_predictions(lines)
    report.steering_events = parse_steering_events(lines)
    report.test_cases = parse_test_cases(lines)

    # Overall status
    passed = sum(1 for t in report.test_cases if t.status == 'PASS')
    total = len(report.test_cases)
    if total > 0:
        report.overall_status = "PASS" if passed == total else "PARTIAL" if passed > 0 else "FAIL"
        report.summary = f"{passed}/{total} tests passed"
    else:
        report.overall_status = "UNKNOWN"
        report.summary = "No test results found"

    return report


def generate_markdown_report(report: TestRunReport) -> str:
    """Generate beautiful markdown report"""
    md = []

    # Header
    md.append(f"# Live LSTM SD-WAN Test Report")
    md.append(f"")
    md.append(f"**Timestamp:** {report.timestamp}")
    md.append(f"**Duration:** {report.duration:.1f}s")
    md.append(f"**Overall Status:** {status_badge(report.overall_status)}")
    md.append(f"**Summary:** {report.summary}")
    md.append(f"")
    md.append(f"---")
    md.append(f"")

    # Topology Build Phases
    md.append(f"## Topology Build Phases")
    md.append(f"")
    if report.topology_phases:
        md.append(f"| Phase | Status | Details |")
        md.append(f"|-------|--------|---------|")
        for phase in report.topology_phases:
            status_icon = {"COMPLETED": "[OK]", "FAILED": "[FAIL]", "STARTED": "[...]"}.get(phase.status, "[?]")
            details = "<br>".join(phase.details[:3])  # First 3 details
            md.append(f"| {phase.name} | {status_icon} {phase.status} | {details} |")
    else:
        md.append(f"*No topology phase data captured*")
    md.append(f"")

    # Network Metrics
    md.append(f"## Network Metrics")
    md.append(f"")
    nm = report.network_metrics
    md.append(f"| Metric | Value |")
    md.append(f"|--------|-------|")
    md.append(f"| Paths UP | {nm.paths_up} / 3 |")
    md.append(f"| Proactive Engine | {'[OK] Enabled' if nm.proactive_enabled else '[FAIL] Disabled'} |")
    md.append(f"| MPLS RTT | {nm.mpls_rtt:.1f} ms |")
    md.append(f"| 5G RTT | {nm.fiveg_rtt:.1f} ms |")
    md.append(f"| INET RTT | {nm.inet_rtt:.1f} ms |")
    md.append(f"")

    # LSTM Predictions
    md.append(f"## LSTM Predictions")
    md.append(f"")
    lp = report.lstm_predictions
    md.append(f"| Metric | Value |")
    md.append(f"|--------|-------|")
    md.append(f"| Total JSONL Entries | {lp.total_entries} |")
    md.append(f"| PRE-CONGESTION Flags | {lp.pre_congestion_flags} |")
    md.append(f"| MPLS Avg Prediction | {lp.mpls_avg_pred:.2%} |")
    md.append(f"| 5G Avg Prediction | {lp.fiveg_avg_pred:.2%} |")
    md.append(f"| INET Avg Prediction | {lp.inet_avg_pred:.2%} |")
    md.append(f"")

    # Steering Events
    md.append(f"## Steering Events")
    md.append(f"")
    se = report.steering_events
    md.append(f"| Event Type | Count |")
    md.append(f"|------------|-------|")
    md.append(f"| Proactive Steers | {se.proactive_steers} |")
    md.append(f"| Reactive Failovers | {se.failovers} |")
    md.append(f"")
    if se.events:
        md.append(f"### Event Details")
        md.append(f"")
        for evt in se.events[-10:]:  # Last 10 events
            md.append(f"- **{evt['type']}**: {evt['line']}")
        md.append(f"")

    # Test Cases
    md.append(f"## Test Cases")
    md.append(f"")
    if report.test_cases:
        md.append(f"| Test | Status |")
        md.append(f"|------|--------|")
        for tc in report.test_cases:
            status_md = {"PASS": "[OK] PASS", "FAIL": "[FAIL] FAIL", "SKIP": "[SKIP] SKIP"}.get(tc.status, tc.status)
            md.append(f"| {tc.name} | {status_md} |")
    else:
        md.append(f"*No test case data captured*")
    md.append(f"")

    # SLA Compliance
    md.append(f"## SLA Compliance Check")
    md.append(f"")
    sla_checks = [
        ("VoIP Path (MPLS)", nm.mpls_rtt, 50, "ms"),
        ("5G Path", nm.fiveg_rtt, 100, "ms"),
        ("INET Path", nm.inet_rtt, 150, "ms"),
    ]
    md.append(f"| Traffic Class | Path | RTT | SLA | Status |")
    md.append(f"|---------------|------|-----|-----|--------|")
    for name, rtt, sla, unit in sla_checks:
        if rtt > 0:
            status = "[OK] PASS" if rtt <= sla else "[FAIL] FAIL"
            md.append(f"| {name} | - | {rtt:.1f}{unit} | <={sla}{unit} | {status} |")
    md.append(f"")

    # Footer
    md.append(f"---")
    md.append(f"")
    md.append(f"*Report generated by analyze_results.py on {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}*")

    return '\n'.join(md)


def status_badge(status: str) -> str:
    """Return markdown badge for status"""
    badges = {
        "PASS": "**✅ PASS**",
        "PARTIAL": "**⚠️ PARTIAL**",
        "FAIL": "**❌ FAIL**",
        "UNKNOWN": "**❓ UNKNOWN**",
    }
    return badges.get(status, status)


def main():
    parser = argparse.ArgumentParser(description='Analyze Live Test Results')
    parser.add_argument('input', nargs='?', default='-',
                        help='Input file (use "-" for stdin)')
    parser.add_argument('-o', '--output', default='log5.md',
                        help='Output markdown file (default: log5.md)')
    parser.add_argument('--json', action='store_true',
                        help='Also output JSON to stdout')
    args = parser.parse_args()

    # Read input
    if args.input == '-':
        content = sys.stdin.read()
    else:
        content = Path(args.input).read_text(encoding='utf-8', errors='replace')

    if not content.strip():
        print("Error: No input content", file=sys.stderr)
        return 1

    # Parse and generate report
    report = parse_output(content)

    # Generate markdown
    markdown = generate_markdown_report(report)

    # Write output with safe encoding
    safe_write(Path(args.output), markdown)
    print("[OK] Report written to " + args.output)

    # Optional JSON output
    if args.json:
        print(json.dumps(report.__dict__, indent=2, default=str))

    return 0


if __name__ == '__main__':
    sys.exit(main())