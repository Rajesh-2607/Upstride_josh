import os
import time
import threading
import uuid
import traceback
import json
import statistics
from typing import Dict, Any


class CrewManager:
    def __init__(self):
        self._lock = threading.Lock()
        self._runs: Dict[str, Dict[str, Any]] = {}

    def get_run_status(self, run_id: str) -> Dict[str, Any]:
        with self._lock:
            if run_id not in self._runs:
                return {"status": "not_found", "logs": [], "result": None}
            run = self._runs[run_id]
            return {
                "status": run["status"],
                "logs": list(run["logs"]),
                "result": run["result"],
                "error": run.get("error")
            }

    def _create_run(self, run_id: str, is_simulation: bool):
        with self._lock:
            self._runs[run_id] = {
                "status": "running",
                "is_simulation": is_simulation,
                "logs": [],
                "result": None,
                "error": None
            }

    def _add_log(self, run_id: str, log_type: str, agent: str, title: str, message: str):
        entry = {
            "timestamp": time.time(),
            "type": log_type,
            "agent": agent,
            "title": title,
            "message": message
        }
        with self._lock:
            if run_id in self._runs:
                self._runs[run_id]["logs"].append(entry)

    def _update_status(self, run_id: str, status: str, result: str = None, error: str = None):
        with self._lock:
            if run_id in self._runs:
                self._runs[run_id]["status"] = status
                if result:
                    self._runs[run_id]["result"] = result
                if error:
                    self._runs[run_id]["error"] = error

    def start_run(self, inputs: Dict[str, Any], api_keys: Dict[str, str]) -> str:
        run_id = str(uuid.uuid4())
        openai_key = api_keys.get("OPENAI_API_KEY") or os.environ.get("OPENAI_API_KEY")
        gemini_key = api_keys.get("GEMINI_API_KEY") or os.environ.get("GEMINI_API_KEY")
        force_simulation = inputs.get("mode") == "simulation"
        has_key = bool(openai_key or gemini_key)
        is_simulation = force_simulation or not has_key

        self._create_run(run_id, is_simulation)

        if is_simulation:
            target = self._run_simulation
            args = (run_id,)
        else:
            if openai_key:
                os.environ["OPENAI_API_KEY"] = openai_key
            if gemini_key:
                os.environ["GEMINI_API_KEY"] = gemini_key
            target = self._run_live
            args = (run_id, api_keys)

        thread = threading.Thread(target=target, args=args, daemon=True)
        thread.start()
        return run_id

    # =========================================================================
    # SHARED HELPER — loads & computes stats from transactions.json
    # =========================================================================

    def _load_transactions(self):
        static_dir = os.path.join(os.path.dirname(__file__), "static")
        tx_path = os.path.join(static_dir, "transactions.json")
        if not os.path.exists(tx_path):
            raise FileNotFoundError("transactions.json not found. Please upload a file first.")
        with open(tx_path, "r") as f:
            return json.load(f)

    def _compute_stats(self, transactions):
        debits = [t["debit"] for t in transactions if t["debit"] > 0]
        credits = [t["credit"] for t in transactions if t["credit"] > 0]
        avg_d = round(statistics.mean(debits), 2) if debits else 0
        std_d = round(statistics.stdev(debits), 2) if len(debits) > 1 else 0
        return debits, credits, avg_d, std_d

    def _build_report(self, transactions, debits, credits, avg_d, std_d,
                      balance_errors, duplicates, large_debits, cash_txns,
                      anomalies, clusters):
        """Assemble the final markdown alert report."""

        critical_rows = ""
        for i, (s, d, a, z) in enumerate(anomalies, 1):
            critical_rows += f"| {i} | {s} | {d} | ₹{a:,} | Z-score: {z}σ above mean |\n"
        for i, (a_sno, b_sno, desc, amt) in enumerate(duplicates, len(anomalies) + 1):
            critical_rows += f"| {i} | {a_sno} & {b_sno} | {desc} | ₹{amt:,} | Exact duplicate debit |\n"
        if not critical_rows:
            critical_rows = "| — | — | — | — | No critical fraud signals detected |\n"

        warning_rows = ""
        for i, t in enumerate(large_debits, 1):
            warning_rows += f"| {i} | {t['s_no']} | {t['description']} | ₹{t['debit']:,} | High-value debit ≥ ₹5,000 |\n"
        for i, (k, v) in enumerate(clusters, len(large_debits) + 1):
            warning_rows += f"| {i} | {[x['s_no'] for x in v]} | {k.title()} (repeated) | — | Category appears {len(v)} times |\n"
        if not warning_rows:
            warning_rows = "| — | — | — | — | No anomaly warnings |\n"

        def fmt_cash(t):
            if t["debit"] > 0:
                return f"- **S.No {t['s_no']}:** {t['description']} — Debit ₹{t['debit']:,}"
            return f"- **S.No {t['s_no']}:** {t['description']} — Credit ₹{t['credit']:,}"

        cash_lines = "\n".join([fmt_cash(t) for t in cash_txns]) or "- No cash/ATM transactions found."

        recommendations = []
        for s, d, a, z in anomalies:
            recommendations.append(f"Investigate S.No {s} ({d} — ₹{a:,}): {z}σ above average. Request merchant receipt.")
        for a_sno, b_sno, desc, amt in duplicates:
            recommendations.append(f"Review S.No {a_sno} & {b_sno}: Identical '{desc}' charge of ₹{amt:,}. Possible double-billing.")
        if cash_txns:
            recommendations.append(f"Monitor {len(cash_txns)} cash/ATM entries. Consider setting a withdrawal ceiling policy.")
        if large_debits:
            recommendations.append(f"Enable 2-factor auth for transactions ≥ ₹5,000 ({len(large_debits)} found).")
        if balance_errors:
            recommendations.append(f"CRITICAL: Balance mismatch at S.No {balance_errors}. Escalate to compliance team immediately.")
        if not recommendations:
            recommendations.append("No immediate actions required. Continue regular monthly auditing.")
        rec_md = "\n".join([f"{i+1}. {r}" for i, r in enumerate(recommendations)])

        risk = "🟢 LOW"
        if anomalies or balance_errors:
            risk = "🔴 HIGH"
        elif len(large_debits) > 3 or len(clusters) > 2:
            risk = "🟡 MEDIUM"

        return f"""# 🚨 Transaction Irregularity Alert Report

**Generated by CrewAI Irregularity Detection Crew**
*Agents: Transaction Parser · Fraud Detection Agent · Anomaly Analyst*

---

## 📊 Analysis Summary

| Metric | Value |
| :--- | :--- |
| **Total Transactions** | {len(transactions)} |
| **Total Debits** | ₹{sum(debits):,} |
| **Total Credits** | ₹{sum(credits):,} |
| **Average Debit** | ₹{avg_d:,} |
| **Std Deviation (Debits)** | ₹{std_d:,} |
| **Balance Integrity** | {'⚠ FAILED — S.No ' + str(balance_errors) if balance_errors else '✅ PASSED'} |
| **Overall Risk Level** | **{risk}** |

---

## 🔴 Critical Alerts

| # | S.No | Description | Amount | Reason |
| :--- | :--- | :--- | :--- | :--- |
{critical_rows}

---

## 🟡 Anomaly Warnings

| # | S.No | Description | Amount | Anomaly |
| :--- | :--- | :--- | :--- | :--- |
{warning_rows}

---

## 💵 Cash & ATM Transactions

{cash_lines}

---

## ✅ Recommended Actions

{rec_md}

---

## 📈 Spending Breakdown

| Category | Count | Total |
| :--- | :--- | :--- |
| Rent & Housing | {sum(1 for t in transactions if 'rent' in t['description'].lower())} | ₹{sum(t['debit'] for t in transactions if 'rent' in t['description'].lower()):,} |
| Groceries & Supermarket | {sum(1 for t in transactions if any(k in t['description'].lower() for k in ['grocery','supermarket']))} | ₹{sum(t['debit'] for t in transactions if any(k in t['description'].lower() for k in ['grocery','supermarket'])):,} |
| Dining & Restaurant | {sum(1 for t in transactions if any(k in t['description'].lower() for k in ['dining','restaurant']))} | ₹{sum(t['debit'] for t in transactions if any(k in t['description'].lower() for k in ['dining','restaurant'])):,} |
| Online Shopping | {sum(1 for t in transactions if any(k in t['description'].lower() for k in ['online shopping','amazon']))} | ₹{sum(t['debit'] for t in transactions if any(k in t['description'].lower() for k in ['online shopping','amazon'])):,} |
| Fuel & Transport | {sum(1 for t in transactions if any(k in t['description'].lower() for k in ['fuel','petrol']))} | ₹{sum(t['debit'] for t in transactions if any(k in t['description'].lower() for k in ['fuel','petrol'])):,} |
| Bills & Insurance | {sum(1 for t in transactions if any(k in t['description'].lower() for k in ['insurance','bill']))} | ₹{sum(t['debit'] for t in transactions if any(k in t['description'].lower() for k in ['insurance','bill'])):,} |

---
*This report was autonomously generated by a 3-agent CrewAI pipeline. All flagged items require human verification before action.*
"""

    # =========================================================================
    # SIMULATION MODE
    # =========================================================================

    def _run_simulation(self, run_id: str):
        try:
            self._add_log(run_id, "info", "System", "Orchestration Started",
                          "Initializing 3-agent Irregularity Detection crew in Simulation Mode...")
            time.sleep(1.5)

            # Load transactions
            transactions = self._load_transactions()
            debits, credits, avg_d, std_d = self._compute_stats(transactions)

            # ── AGENT 1: Transaction Parser ──────────────────────────────────
            self._add_log(run_id, "info", "System", "Active Agent",
                          "Task assigned to **Transaction Parser** (Data Preprocessing Specialist)")
            time.sleep(0.8)

            self._add_log(run_id, "thought", "Transaction Parser", "Initializing Analysis",
                          "Loading transactions.json — will parse all entries, compute descriptive statistics, "
                          "and verify every running balance before handing off to the fraud agent.")
            time.sleep(2.0)

            self._add_log(run_id, "tool", "Transaction Parser", "Tool: Read Transactions JSON",
                          f"Loaded {len(transactions)} records from transactions.json")
            time.sleep(1.5)

            self._add_log(run_id, "info", "Transaction Parser", "Dataset Parsed",
                          f"Transactions: {len(transactions)}\n"
                          f"Total Debits:  ₹{sum(debits):,} | Total Credits: ₹{sum(credits):,}\n"
                          f"Average Debit: ₹{avg_d:,} | Std Dev: ₹{std_d:,}\n"
                          f"Max Single Debit: ₹{max(debits):,}")
            time.sleep(1.5)

            # Balance integrity check
            balance_errors = []
            for i in range(1, len(transactions)):
                prev = transactions[i - 1]["balance"]
                curr = transactions[i]
                if abs((prev + curr["credit"] - curr["debit"]) - curr["balance"]) > 1:
                    balance_errors.append(curr["s_no"])

            if balance_errors:
                self._add_log(run_id, "alert", "Transaction Parser", "⚠ Balance Integrity FAILED",
                              f"Balance mismatch at S.No(s): {balance_errors}. Flagging for fraud review.")
            else:
                self._add_log(run_id, "finish", "Transaction Parser", "Balance Integrity: ✅ PASSED",
                              "All running balances verified — no ledger discrepancies found.")
            time.sleep(1.2)

            self._add_log(run_id, "finish", "Transaction Parser", "Preprocessing Complete",
                          "Clean analytical dataset ready. Passing to Fraud Detection Agent.")
            time.sleep(0.8)

            # ── AGENT 2: Fraud Detection Agent ──────────────────────────────
            self._add_log(run_id, "info", "System", "Active Agent",
                          "Task assigned to **Fraud Detection Agent** (Financial Fraud Investigator)")
            time.sleep(0.8)

            self._add_log(run_id, "thought", "Fraud Detection Agent", "Fraud Pattern Scan",
                          "Scanning for: duplicate description+amount pairs, high-velocity cash withdrawals, "
                          "and suspiciously large round-number debits.")
            time.sleep(2.0)

            # Duplicate detection
            self._add_log(run_id, "tool", "Fraud Detection Agent", "Tool: Duplicate Pattern Scanner",
                          "Grouping transactions by (description, debit_amount) pairs...")
            time.sleep(1.8)

            seen, duplicates = {}, []
            for t in transactions:
                if t["debit"] > 0:
                    key = (t["description"], t["debit"])
                    if key in seen:
                        duplicates.append((seen[key]["s_no"], t["s_no"], t["description"], t["debit"]))
                    else:
                        seen[key] = t

            if duplicates:
                msg = "\n".join([f"S.No {a} & {b}: '{d}' — ₹{amt:,}" for a, b, d, amt in duplicates])
                self._add_log(run_id, "alert", "Fraud Detection Agent", "🔴 Duplicate Transactions Found", msg)
            else:
                self._add_log(run_id, "info", "Fraud Detection Agent", "Duplicates: CLEAR",
                              "No exact duplicate debit pairs detected.")
            time.sleep(1.5)

            # Cash cluster
            self._add_log(run_id, "tool", "Fraud Detection Agent", "Tool: Cash Velocity Analyzer",
                          "Identifying ATM / cash withdrawal clusters...")
            time.sleep(1.5)

            cash_txns = [t for t in transactions
                         if any(k in t["description"].lower()
                                for k in ["atm", "cash withdrawal", "cash deposit"])]
            if cash_txns:
                msg = "\n".join([f"S.No {t['s_no']}: {t['description']} — "
                                 f"₹{t['debit']:,}" if t["debit"] else f"₹{t['credit']:,}"
                                 for t in cash_txns])
                self._add_log(run_id, "alert", "Fraud Detection Agent",
                              f"🟡 Cash Cluster — {len(cash_txns)} entries", msg)
            time.sleep(1.2)

            # Large debits
            large_debits = [t for t in transactions if t["debit"] >= 5000]
            if large_debits:
                msg = "\n".join([f"S.No {t['s_no']}: {t['description']} — ₹{t['debit']:,}"
                                 for t in large_debits])
                self._add_log(run_id, "alert", "Fraud Detection Agent",
                              f"🟡 High-Value Debits ≥ ₹5,000 ({len(large_debits)} found)", msg)
            time.sleep(1.2)

            self._add_log(run_id, "finish", "Fraud Detection Agent", "Fraud Scan Complete",
                          f"Found {len(duplicates)} duplicates, {len(cash_txns)} cash entries, "
                          f"{len(large_debits)} high-value debits. Handing off to Anomaly Analyst.")
            time.sleep(0.8)

            # ── AGENT 3: Anomaly Analyst ─────────────────────────────────────
            self._add_log(run_id, "info", "System", "Active Agent",
                          "Task assigned to **Anomaly Analyst** (Statistical Outlier Specialist)")
            time.sleep(0.8)

            self._add_log(run_id, "thought", "Anomaly Analyst", "Statistical Profiling",
                          f"Computing Z-scores across {len(debits)} debit entries. "
                          f"Mean=₹{avg_d:,}, Std=₹{std_d:,}. Flagging Z > 2.0 as outliers.")
            time.sleep(2.0)

            self._add_log(run_id, "tool", "Anomaly Analyst", "Tool: Z-Score Outlier Engine",
                          "Running: Z = (debit − mean) / std_dev for each transaction...")
            time.sleep(1.8)

            anomalies = []
            for t in transactions:
                if t["debit"] > 0 and std_d > 0:
                    z = round((t["debit"] - avg_d) / std_d, 2)
                    if z > 2.0:
                        anomalies.append((t["s_no"], t["description"], t["debit"], z))

            if anomalies:
                msg = "\n".join([f"S.No {s}: '{d}' — ₹{a:,} (Z={z}σ)" for s, d, a, z in anomalies])
                self._add_log(run_id, "alert", "Anomaly Analyst", "🔴 Statistical Outliers (Z > 2.0σ)", msg)
            else:
                self._add_log(run_id, "info", "Anomaly Analyst", "Z-Score Scan: CLEAR",
                              "All transactions within 2 standard deviations of mean.")
            time.sleep(1.5)

            # Category velocity
            self._add_log(run_id, "tool", "Anomaly Analyst", "Tool: Category Velocity Checker",
                          "Scanning for repeated categories appearing 3+ times...")
            time.sleep(1.2)

            groups = {}
            for t in transactions:
                key = t["description"].lower().split()[0]
                groups.setdefault(key, []).append(t)
            clusters = [(k, v) for k, v in groups.items() if len(v) >= 3]

            if clusters:
                msg = "\n".join([f"'{k.title()}' — {len(v)} occurrences at S.No {[x['s_no'] for x in v]}"
                                 for k, v in clusters])
                self._add_log(run_id, "alert", "Anomaly Analyst", "🟡 Repeated Category Patterns", msg)
            time.sleep(1.0)

            self._add_log(run_id, "finish", "Anomaly Analyst", "Analysis Complete",
                          f"Detected {len(anomalies)} Z-score outliers and {len(clusters)} velocity patterns. "
                          "Compiling final report...")
            time.sleep(1.0)

            self._add_log(run_id, "info", "System", "Generating Report",
                          "All 3 agents finished. Building Alert Summary Report...")
            time.sleep(1.2)

            result = self._build_report(
                transactions, debits, credits, avg_d, std_d,
                balance_errors, duplicates, large_debits, cash_txns, anomalies, clusters
            )
            self._update_status(run_id, "completed", result=result)
            self._add_log(run_id, "info", "System", "✅ Done",
                          "Irregularity detection complete. Report ready for review.")

        except Exception as e:
            tb = traceback.format_exc()
            self._add_log(run_id, "error", "System", "Analysis Failed", str(e))
            self._update_status(run_id, "failed", error=str(e) + "\n" + tb)

    # =========================================================================
    # LIVE MODE (GPT-4o Mini via CrewAI)
    # =========================================================================

    def _run_live(self, run_id: str, api_keys: Dict[str, str]):
        # Patch stdout/stderr to tolerate non-ASCII on Windows CP1252 terminals.
        # CrewAI's PRINTER.print() calls the built-in print() which uses the
        # process stdout encoding — this makes it safe without losing functionality.
        import sys, io
        for stream_name in ("stdout", "stderr"):
            stream = getattr(sys, stream_name)
            if hasattr(stream, "buffer") and getattr(stream, "encoding", "utf-8").lower() != "utf-8":
                setattr(sys, stream_name,
                        io.TextIOWrapper(stream.buffer, encoding="utf-8", errors="replace", line_buffering=True))
        try:
            from crewai import Agent, Task, Crew, LLM
            from crewai.tools import tool

            @tool("Read Transactions JSON")
            def read_transactions(dummy: str = "load") -> str:
                """Reads the uploaded transactions JSON and returns a full structured summary for analysis."""
                try:
                    transactions = self._load_transactions()
                    debits, credits, avg_d, std_d = self._compute_stats(transactions)
                    lines = [
                        f"LOADED {len(transactions)} TRANSACTIONS",
                        f"Total Debit: Rs.{sum(debits):,} | Total Credit: Rs.{sum(credits):,}",
                        f"Avg Debit: Rs.{avg_d:,} | Std Dev: Rs.{std_d:,}",
                        "", "FULL LIST:"
                    ]
                    for t in transactions:
                        line = f"S.No {t['s_no']}: {t['description']}"
                        if t["debit"] > 0:
                            line += f" | Debit Rs.{t['debit']:,}"
                        if t["credit"] > 0:
                            line += f" | Credit Rs.{t['credit']:,}"
                        line += f" | Balance Rs.{t['balance']:,}"
                        lines.append(line)
                    return "\n".join(lines)
                except Exception as e:
                    return f"Error: {str(e)}"

            llm_model = api_keys.get("LLM_MODEL") or os.environ.get("LLM_MODEL", "gpt-4o-mini")
            if "gemini" in llm_model.lower():
                api_key = api_keys.get("GEMINI_API_KEY") or os.environ.get("GEMINI_API_KEY")
            else:
                api_key = api_keys.get("OPENAI_API_KEY") or os.environ.get("OPENAI_API_KEY")

            self._add_log(run_id, "info", "System", "Initializing LLM",
                          f"Connecting to model: '{llm_model}'...")
            try:
                llm = LLM(model=llm_model, api_key=api_key, temperature=0.2)
            except Exception:
                llm = LLM(model=llm_model)

            def step_cb(role):
                def callback(step):
                    try:
                        if hasattr(step, "tool"):
                            thought = getattr(step, "thought", "")
                            if thought:
                                self._add_log(run_id, "thought", role, "Reasoning", thought)
                            self._add_log(run_id, "tool", role,
                                          f"Tool: {getattr(step, 'tool', 'Unknown')}",
                                          str(getattr(step, "tool_input", "")))
                        elif hasattr(step, "output"):
                            out = str(getattr(step, "output", ""))[:500]
                            thought = getattr(step, "thought", "")
                            if thought:
                                self._add_log(run_id, "thought", role, "Reasoning", thought)
                            self._add_log(run_id, "finish", role, "Step Done",
                                          out + ("..." if len(out) == 500 else ""))
                        else:
                            self._add_log(run_id, "info", role, "Progress",
                                          str(step)[:300])
                    except Exception:
                        pass
                return callback

            self._add_log(run_id, "info", "System", "Crew Assembly", "Building 3-agent detection crew...")

            parser = Agent(
                role="Transaction Parser",
                goal="Load and preprocess the full transactions JSON. Compute total debits, total credits, "
                     "average debit, standard deviation, and verify balance integrity for each row.",
                backstory="You are a data preprocessing specialist with deep expertise in financial data structures. "
                          "You verify every row before analysis begins.",
                llm=llm, tools=[read_transactions], verbose=True,
                step_callback=step_cb("Transaction Parser")
            )

            fraud_agent = Agent(
                role="Fraud Detection Agent",
                goal="Detect fraud signals: duplicate description+amount pairs, high-velocity cash withdrawals, "
                     "balance integrity violations, and large round-number debits >= Rs.5000.",
                backstory="You are a certified fraud investigator trained to detect money laundering patterns, "
                          "duplicate billing, and suspicious cash flows in bank statement data.",
                llm=llm, verbose=True,
                step_callback=step_cb("Fraud Detection Agent")
            )

            anomaly_agent = Agent(
                role="Anomaly Analyst",
                goal="Apply Z-score analysis on debits (flag Z > 2.0), detect repeated category clusters, "
                     "and compile ALL findings into one comprehensive markdown alert report.",
                backstory="You are a quantitative risk analyst specialising in behavioral finance and "
                          "statistical anomaly detection using Z-score and IQR methods.",
                llm=llm, verbose=True,
                step_callback=step_cb("Anomaly Analyst")
            )

            task1 = Task(
                description=(
                    "Use the Read Transactions JSON tool to load all records. Output: total count, "
                    "total debits, total credits, avg debit, std deviation, max debit, and a balance "
                    "integrity check (balance = prev_balance + credit - debit for each row). "
                    "List any rows where the balance does not match. Format as clean markdown."
                ),
                expected_output="Markdown preprocessing report with statistics and balance verification.",
                agent=parser
            )

            task2 = Task(
                description=(
                    "Using the parser report, scan for:\n"
                    "1. Duplicate transactions (same description + same debit amount)\n"
                    "2. Cash/ATM withdrawal clusters\n"
                    "3. All debits >= Rs.5000 -- list each with S.No and description\n"
                    "4. Any balance integrity violations flagged by the parser\n"
                    "Format each as a separate markdown section with tables."
                ),
                expected_output="Fraud signals report with tables for each fraud pattern.",
                agent=fraud_agent
            )

            task3 = Task(
                description=(
                    "Using all previous findings:\n"
                    "1. Compute Z = (debit - mean) / std for each debit. Flag Z > 2.0\n"
                    "2. List categories appearing 3+ times and their combined spend\n"
                    "3. Compile EVERYTHING into one professional Alert Summary Report with:\n"
                    "   - Summary stats table\n"
                    "   - Critical Alerts table (fraud)\n"
                    "   - Anomaly Warnings table (Z-score outliers)\n"
                    "   - Spending Breakdown table\n"
                    "   - Numbered Recommended Actions\n"
                    "   - Overall Risk Rating: LOW / MEDIUM / HIGH\n"
                    "Make it precise, professional, and actionable."
                ),
                expected_output="Complete Transaction Irregularity Alert Report in beautifully formatted markdown.",
                agent=anomaly_agent
            )

            self._add_log(run_id, "info", "System", "Crew Assembled",
                          "3 agents · 3 sequential tasks · Launching kickoff...")

            crew = Crew(agents=[parser, fraud_agent, anomaly_agent],
                        tasks=[task1, task2, task3], verbose=True)
            result = crew.kickoff()

            self._update_status(run_id, "completed", result=str(result))
            self._add_log(run_id, "info", "System", "✅ Done",
                          "Live analysis complete. Report generated successfully.")

        except Exception as e:
            tb = traceback.format_exc()
            self._add_log(run_id, "error", "System", "Live Execution Failed", str(e))
            self._update_status(run_id, "failed", error=str(e) + "\n" + tb)
