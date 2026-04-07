from __future__ import annotations
import io
import os
import re
import json
import sys
from pathlib import Path
from datetime import datetime
from contextlib import redirect_stdout
from dotenv import load_dotenv
from typing import Dict, Any, List, Optional, Tuple
from langchain_openai import AzureChatOpenAI
from langchain_core.messages import SystemMessage, HumanMessage, ToolMessage
from langchain_core.tools import tool
try:
    from langchain_experimental.tools import PythonREPLTool as ExperimentalPythonREPLTool
except Exception:
    ExperimentalPythonREPLTool = None

# Your tools
from src.tools.tools import (
    get_column_data,
    get_attributes_by_table,
    get_table_details,
)

load_dotenv()

for _stream_name in ("stdout", "stderr"):
    _stream = getattr(sys, _stream_name, None)
    try:
        if _stream is not None and hasattr(_stream, "reconfigure"):
            _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def _execute_python_repl_code(query: str) -> str:
    """
    Minimal local fallback for PythonREPLTool when langchain_experimental is not installed.
    Executes code and returns captured stdout.
    """
    # COMMENTO: Gestisce execute python repl code.
    output = io.StringIO()
    globals_dict: Dict[str, Any] = {"__name__": "__main__"}
    locals_dict: Dict[str, Any] = {}
    try:
        with redirect_stdout(output):
            exec(query, globals_dict, locals_dict)
    except Exception as exc:
        return f"Python REPL error: {exc}"
    return output.getvalue() or "Execution completed."


def _build_fallback_python_repl_tool():
    @tool("python_repl")
    # COMMENTO: Costruisce fallback python repl tool.
    def _python_repl_tool(query: str) -> str:
        """Execute Python code and return captured stdout."""
        # COMMENTO: Gestisce python repl tool.
        return _execute_python_repl_code(query)

    return _python_repl_tool

# -----------------------
# LLM bootstrap
# -----------------------
def _init_llm() -> AzureChatOpenAI:
    """Initialize Azure OpenAI LLM with gpt-5-nano for better rate limits."""
    # COMMENTO: Gestisce init llm.
    use_nano = os.getenv("USE_GPT5_NANO_FOR_CHARTING", "true").lower() == "true"
    llm_timeout = float(os.getenv("CHARTING_AGENT_TIMEOUT_SECONDS", "35"))
    llm_max_retries = int(os.getenv("CHARTING_AGENT_MAX_RETRIES", "1"))

    if use_nano:
        return AzureChatOpenAI(
            azure_endpoint=os.getenv("AZURE_OPENAI_ENDPOINT_FOR_GPT5_NANO"),
            api_key=os.getenv("AZURE_OPENAI_GPT5_NANO_DEPLOYMENT_KEY"),
            api_version=os.getenv("AZURE_OPENAI_GPT5_NANO_API_VERSION"),
            deployment_name=os.getenv("AZURE_OPENAI_GPT5_NANO_DEPLOYMENT_NAME"),
            timeout=llm_timeout,
            max_retries=llm_max_retries,
        )

    # Fallback to standard deployment
    required = [
        "AZURE_OPENAI_ENDPOINT",
        "AZURE_OPENAI_API_KEY",
        "AZURE_OPENAI_API_VERSION",
        "AZURE_OPENAI_DEPLOYMENT_NAME",
    ]
    missing = [v for v in required if not os.getenv(v)]
    if missing:
        raise ValueError(f"Missing required environment variables: {missing}")
    return AzureChatOpenAI(
        azure_endpoint=os.getenv("AZURE_OPENAI_ENDPOINT"),
        api_key=os.getenv("AZURE_OPENAI_API_KEY"),
        api_version=os.getenv("AZURE_OPENAI_API_VERSION"),
        deployment_name=os.getenv("AZURE_OPENAI_DEPLOYMENT_NAME"),
        timeout=llm_timeout,
        max_retries=llm_max_retries,
    )


# -----------------------
# Helpers
# -----------------------
def _sanitize_filename(s: str) -> str:
    # COMMENTO: Sanifica filename.
    s = s or "chart"
    s = re.sub(r"[^\w\-]+", "_", s.strip().lower())
    s = re.sub(r"_+", "_", s).strip("_")
    return s or "chart"


def _extract_year_filter(notes: List[str] | str) -> Optional[Tuple[str, int]]:
    """
    Notes like:
      - "Filter Incident_Detection_Date to 2024 when generating the chart"
      - "filter something_date to 2023"
    Returns (column, year) if found, else None.
    """
    # COMMENTO: Estrae year filter.
    if not notes:
        return None
    if isinstance(notes, str):
        notes_list = [notes]
    else:
        notes_list = notes

    pat = re.compile(r"filter\s+([A-Za-z0-9_\-\(\)\/\s]+?)\s+to\s+(20\d{2})", re.IGNORECASE)
    for n in notes_list:
        m = pat.search(n)
        if m:
            col = m.group(1).strip()
            year = int(m.group(2))
            return (col, year)
    return None


def _build_plan(
    table_info: str,
    columns_info: Dict[str, List[str]],
    chart_type: str,
    notes: List[str] | str | None,
) -> Dict[str, Any]:
    """Create a deterministic plan the REPL must follow."""
    # COMMENTO: Costruisce plan.
    time_cols = (columns_info.get("time") or [])
    cat_cols = (columns_info.get("categories") or [])
    meas_cols = (columns_info.get("measures") or [])

    group_by = list(time_cols) + list(cat_cols)
    x_axis = (time_cols[:1] or cat_cols[:1] or [None])[0]

    # Simple filter extraction (extend as needed)
    year_filter = _extract_year_filter(notes or [])

    plan = {
        "table": table_info,
        "group_by": group_by,                 # list[str]
        "x_axis": x_axis,                     # str | None
        "measures": meas_cols,                # list[str]
        "apply_year_filter": year_filter,     # [col, year] | None
        "chart_type": chart_type,             # echo
    }
    return plan


# -----------------------
# Agent
# -----------------------
class ChartingAgent:
    """ReAct-style agent that generates charts using PythonREPLTool with a deterministic PLAN."""

    def __init__(self):
        # COMMENTO: Inizializza l'istanza.
        self.llm = _init_llm()
        print("ChartingAgent initialized")
        self.python_repl = ExperimentalPythonREPLTool() if ExperimentalPythonREPLTool is not None else _build_fallback_python_repl_tool()

        self.tools = [
            get_column_data,
            get_attributes_by_table,
            get_table_details,
            self.python_repl,
        ]
        self.tool_map = {t.name: t for t in self.tools}
        self.llm_with_tools = self.llm.bind_tools(self.tools)

    def _compose_prompt(
        self,
        table_info: str,
        columns_info: Dict[str, List[str]],
        chart_type: str,
        additional_context: Optional[str],
        timestamp: str,
        plan: Dict[str, Any],
    ) -> str:
        """
        Compose a deterministic prompt with a PLAN the REPL must follow.
        Uses matplotlib only (no seaborn/plotly dependency).
        """
        # COMMENTO: Gestisce compose prompt.
        safe_prefix = _sanitize_filename(chart_type)
        chart_filename = f"{safe_prefix}_{timestamp}.png"

        # Columns union (for get_column_data)
        all_columns: List[str] = []
        for k in ("time", "categories", "measures"):
            if columns_info.get(k):
                all_columns.extend(columns_info[k])

        # Human content
        return f"""Create a {chart_type} with the following specifications.

TABLE: {table_info}
COLUMNS_TO_RETRIEVE: {json.dumps(all_columns)}

DATA PLAN (MANDATORY, DO NOT CHANGE KEYS OR TYPES):
{json.dumps(plan)}

REQUIREMENTS (MANDATORY):
1) First call get_column_data with: table=TABLE, columns=COLUMNS_TO_RETRIEVE. The tool returns JSON rows.
2) Then use python_repl to:
   - import json, pandas as pd, matplotlib.pyplot as plt, matplotlib.dates as mdates, numpy as np
   - df = pd.DataFrame(json.loads(DATA_JSON_FROM_TOOL))
   - print('DataFrame shape:', df.shape); print('Columns:', list(df.columns)); print(df.head(3))
   - If plan['apply_year_filter'] is not None:
       col, year = plan['apply_year_filter']
       if col in df.columns:
           try:
               # Convert to datetime with unit='ms' for timestamp integers
               df[col] = pd.to_datetime(df[col], unit='ms', errors='coerce')
               df = df[df[col].dt.year == int(year)]
           except Exception:
               pass
   - group_by = plan['group_by']
   - measures = [m for m in plan['measures'] if m in df.columns]
   - if not measures:
       print('No valid measures found')
       print(list(df.columns))
       raise RuntimeError('No valid measures found')

   # CRITICAL: Filter group_by to only existing columns
   - group_by_valid = [g for g in group_by if g in df.columns]

   # Aggregate (SIMPLE PATTERN - DO NOT MODIFY)
   - if group_by_valid:
       # Build aggregation dict: each measure gets 'sum'
       agg_dict = {{}}
       for m in measures:
           agg_dict[m] = 'sum'
       # Group and aggregate - use as_index=False to keep group columns
       df = df.groupby(group_by_valid, as_index=False).agg(agg_dict)
   - group_by = group_by_valid  # update group_by for later use

   # X axis
   - x = plan['x_axis']
   - if x is not None and x in df.columns:
       # If datetime-like column name or dtype, convert to datetime
       is_datetime_col = 'date' in str(df[x].dtype).lower() or 'time' in str(df[x].dtype).lower()
       is_datetime_name = 'date' in x.lower() or 'time' in x.lower()
       # Also check if it's an integer that looks like a timestamp (13 digits = milliseconds)
       is_timestamp = False
       if pd.api.types.is_integer_dtype(df[x]) and df[x].notna().any():
           sample_val = df[x].dropna().iloc[0]
           is_timestamp = 1000000000000 <= abs(sample_val) <= 9999999999999  # 13 digits

       if is_datetime_col or is_datetime_name or is_timestamp:
           try:
               df[x] = pd.to_datetime(df[x], unit='ms', errors='coerce')
           except Exception:
               pass

   # CHARTING (matplotlib only)
   plt.figure(figsize=(12, 6))

   ct = (plan['chart_type'] or '').lower()
   if ct.startswith('line'):
       # Require an x axis
       assert x is not None and x in df.columns, 'Line chart requires a valid x axis (time or category)'
       for m in measures:
           if m in df.columns:
               plt.plot(df[x], df[m], marker='o', linewidth=2, label=m)
       plt.xlabel(x); plt.ylabel('Value'); plt.legend(); plt.grid(True, alpha=0.3)
       # Format x-axis for datetime data
       if pd.api.types.is_datetime64_any_dtype(df[x]):
           plt.gca().xaxis.set_major_formatter(mdates.DateFormatter('%Y-%m-%d'))
           plt.gca().xaxis.set_major_locator(mdates.AutoDateLocator())
           plt.gcf().autofmt_xdate()

   elif ct.startswith('bar'):
       # Use x if available, else the first group_by column, else make a single bar
       if x is None or x not in df.columns:
           xeff = (group_by[0] if group_by else measures[0])
       else:
           xeff = x
       m0 = measures[0]
       tmp = df[[xeff, m0]].copy() if xeff in df.columns and m0 in df.columns else df.copy()
       if xeff in tmp.columns and m0 in tmp.columns:
           tmp = tmp.sort_values(m0, ascending=False).head(50)
           bars = plt.bar(tmp[xeff].astype(str), tmp[m0])
           plt.xticks(rotation=45, ha='right'); plt.xlabel(str(xeff)); plt.ylabel(str(m0))
       else:
           # Single total bar
           total = df[m0].sum() if m0 in df.columns else 0
           plt.bar([m0], [total]); plt.ylabel('Value')

   elif ct.startswith('pie'):
       # Need one category-like x and one measure
       m0 = measures[0]
       xeff = x if (x is not None and x in df.columns) else (group_by[0] if group_by else None)
       assert xeff is not None and xeff in df.columns, 'Pie chart requires a category axis'
       agg = df.groupby(xeff, as_index=False)[m0].sum()
       agg = agg.sort_values(m0, ascending=False).head(10)
       values = agg[m0].values
       labels = agg[xeff].astype(str).values
       # Matplotlib pie
       plt.pie(values, labels=labels, autopct='%1.1f%%', startangle=90)
       plt.axis('equal')

   elif ct.startswith('scatter'):
       assert len(measures) >= 2, 'Scatter requires two measures'
       m0, m1 = measures[0], measures[1]
       assert m0 in df.columns and m1 in df.columns, 'Measures not found for scatter'
       plt.scatter(df[m0], df[m1], alpha=0.7)
       plt.xlabel(m0); plt.ylabel(m1)

   elif ct.startswith('box'):
       # Box needs a category axis
       xeff = x if (x is not None and x in df.columns) else (group_by[0] if group_by else None)
       assert xeff is not None and xeff in df.columns, 'Box plot needs a category axis'
       m0 = measures[0]
       # Basic vanilla matplotlib boxplot per category
       order = list(dict.fromkeys(df[xeff].astype(str).tolist()))[:50]  # preserve order, cap size
       data = [df[df[xeff].astype(str) == cat][m0].dropna().values for cat in order if m0 in df.columns]
       plt.boxplot(data, labels=order, vert=True, showmeans=True)
       plt.xticks(rotation=45, ha='right'); plt.xlabel(xeff); plt.ylabel(m0)

   elif ct.startswith('table') or ct == 'table':
       # Create a matplotlib table visualization
       # Select columns to display: time, categories, and measures
       display_cols = []
       if x and x in df.columns:
           display_cols.append(x)
       for col in group_by:
           if col in df.columns and col not in display_cols:
               display_cols.append(col)
       for col in measures:
           if col in df.columns and col not in display_cols:
               display_cols.append(col)

       # Limit to first 20 rows for readability
       table_df = df[display_cols].head(20) if display_cols else df.head(20)

       # Format datetime columns to string
       for col in table_df.columns:
           if pd.api.types.is_datetime64_any_dtype(table_df[col]):
               table_df[col] = table_df[col].dt.strftime('%Y-%m-%d')

       # Close existing figure and create new one for table
       plt.close()
       fig = plt.figure(figsize=(14, max(6, len(table_df) * 0.4)))
       ax = fig.add_subplot(111)
       ax.axis('tight')
       ax.axis('off')

       # Create table from dataframe
       cell_text = table_df.values.tolist()
       col_labels = list(table_df.columns)

       table = ax.table(
           cellText=cell_text,
           colLabels=col_labels,
           cellLoc='left',
           loc='center',
           colWidths=[1.0/len(col_labels)] * len(col_labels)
       )

       table.auto_set_font_size(False)
       table.set_fontsize(9)
       table.scale(1, 2.0)

       # Style header row (blue background, white text, bold)
       for i in range(len(col_labels)):
           cell = table[(0, i)]
           cell.set_facecolor('#4472C4')
           cell.set_text_props(weight='bold', color='white')

       # Alternate row colors for data rows
       for row_idx in range(1, len(table_df) + 1):
           for col_idx in range(len(col_labels)):
               cell = table[(row_idx, col_idx)]
               if row_idx % 2 == 0:
                   cell.set_facecolor('#F2F2F2')
               else:
                   cell.set_facecolor('#FFFFFF')

   else:
       raise ValueError('Unsupported chart type: ' + str(plan['chart_type']))

   title = {json.dumps((additional_context or '').strip())}
   try:
       import textwrap
       if title:
           title = "\\n".join(textwrap.wrap(title, width=90))
   except Exception:
       pass
   plt.title(title)
   plt.tight_layout()

   chart_path = f'charts/{chart_filename}'
   plt.savefig(chart_path, dpi=300, bbox_inches='tight')
   plt.close()
   print(f'Chart saved to: {{"charts/{chart_filename}"}}')

DEBUGGING:
- Always print df.shape, list(df.columns), and head(3) before plotting.
- On KeyError / empty data, retry by printing diagnostics.

MAX ATTEMPTS: 3
"""

    # -----------------------
    # Public API
    # -----------------------
    def create_chart(
        self,
        table_info: str,
        columns_info: Dict[str, List[str]],
        chart_type: str,
        additional_context: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Create a chart based on the provided specifications.
        """
        # COMMENTO: Crea chart.
        try:
            charts_dir = Path("charts")
            charts_dir.mkdir(exist_ok=True)
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")

            # Build deterministic plan (parses simple filters from additional_context/notes text)
            plan = _build_plan(
                table_info=table_info,
                columns_info=columns_info,
                chart_type=chart_type,
                notes=additional_context or "",
            )

            # System prompt
            sys_instructions = """You are a Chart Generation Agent that follows a deterministic PLAN.

Workflow:
1) Always call get_column_data first to fetch rows for the listed columns.
2) Then use python_repl to execute the EXACT code pattern provided in the user prompt.

CRITICAL RULES:
- COPY the code pattern from the user prompt EXACTLY - do NOT modify it
- Do NOT use advanced pandas operations like pivot, melt, reset_index with parameters, etc.
- Do NOT rename columns or use custom index operations
- Use ONLY basic operations: groupby(cols, as_index=False).agg(dict), filtering, plotting
- Follow the matplotlib patterns EXACTLY as shown
- Use EXACT column names from the data (including special characters)
- If an operation fails, print df.shape, df.columns, df.head(3) and simplify the chart

Chart saving:
- Save to charts/<name>_TIMESTAMP.png
- Print the full path EXACTLY like: "Chart saved to: charts/....png"

DO NOT improvise or use creative pandas code. Stick to the simple, proven patterns provided.
"""
            sys_prompt = SystemMessage(content=sys_instructions)

            # Compose deterministic human message with PLAN
            human_content = self._compose_prompt(
                table_info=table_info,
                columns_info=columns_info,
                chart_type=chart_type,
                additional_context=additional_context,
                timestamp=timestamp,
                plan=plan,
            )
            human = HumanMessage(content=human_content)

            # ReAct loop
            messages: List[Any] = [sys_prompt, human]
            chart_path = None
            max_iterations = 15
            retries = 0
            max_retries = 3

            for _ in range(max_iterations):
                ai = self.llm_with_tools.invoke(messages)
                messages.append(ai)
                calls = getattr(ai, "tool_calls", None)

                if not calls:
                    # Look for printed chart path
                    m = re.search(r'charts/[\w\-\./]+\.png', str(ai.content))
                    if m and Path(m.group(0)).exists():
                        chart_path = m.group(0)
                    break

                for call in calls:
                    name = call.get("name")
                    args = call.get("args") or {}
                    tool = self.tool_map.get(name)
                    tool_id = call.get("id", "")

                    if not tool:
                        messages.append(ToolMessage(content=f"Unknown tool: {name}", tool_call_id=tool_id))
                        continue

                    try:
                        if name == "python_repl":
                            code = args.get("query", args.get("code", ""))
                            print(f"      Executing Python code (first 200 chars): {code[:200]}")
                            result = self.python_repl.invoke({"query": code})
                            print(f"      Python result (first 300 chars): {str(result)[:300]}")
                        else:
                            print(f"      Executing tool: {name}")
                            result = tool.invoke(args)

                        messages.append(ToolMessage(content=str(result), tool_call_id=tool_id))

                        # Detect chart path in REPL output
                        if name == "python_repl":
                            m = re.search(r'charts/[\w\-\./]+\.png', str(result))
                            if m and Path(m.group(0)).exists():
                                chart_path = m.group(0)
                                print(f"      Chart file detected: {chart_path}")

                    except Exception as e:
                        retries += 1
                        err_str = str(e)
                        err = f"Tool error: {err_str}"
                        print(f"      Tool execution error: {err_str[:300]}")
                        import traceback
                        traceback.print_exc()

                        # Provide specific retry guidance based on error type
                        if "KeyError" in err_str:
                            retry_msg = f"""Retry {retries}/{max_retries} - Column name error:
- Print df.columns to see actual column names
- Use ONLY columns that exist in df.columns
- Copy column names EXACTLY (including special characters, spaces, parentheses)"""
                        elif "reset_index" in err_str or "unexpected keyword" in err_str:
                            retry_msg = f"""Retry {retries}/{max_retries} - Pandas API error:
- DO NOT use reset_index with parameters like name=...
- Use ONLY: groupby(cols, as_index=False).agg(dict)
- Avoid pivot, melt, or other advanced pandas operations
- Stick to basic filtering and groupby patterns"""
                        elif "groupby" in err_str or "not found" in err_str:
                            retry_msg = f"""Retry {retries}/{max_retries} - Groupby error:
- Filter group_by columns: group_by_valid = [g for g in group_by if g in df.columns]
- Print df.columns to verify
- Use only valid columns"""
                        else:
                            retry_msg = f"""Retry {retries}/{max_retries}:
- Print df.shape, df.columns, df.head(3)
- Verify ALL column names exist in df.columns before using them
- Use simpler matplotlib code (basic plot/bar/pie only)
- Save and print the chart path"""

                        messages.append(ToolMessage(content=err, tool_call_id=tool_id))
                        messages.append(HumanMessage(content=retry_msg))
                        if retries >= max_retries:
                            break

                if chart_path:
                    break

            # Fallback: try to find a freshly saved file with the timestamp
            if not chart_path:
                matches = sorted(Path("charts").glob(f"*{timestamp}*.png"))
                if matches:
                    chart_path = str(matches[-1])

            # If still no chart, provide detailed error
            if not chart_path:
                error_msg = f"Chart creation failed: No chart file was generated after {max_iterations} iterations. "
                error_msg += f"Retries: {retries}/{max_retries}. "
                if messages:
                    last_msg = str(messages[-1])[:500]
                    error_msg += f"Last message: {last_msg}"
                print(f"    {error_msg}")

                return {
                    "status": "failed",
                    "error_message": error_msg,
                    "chart_path": None,
                    "file_path": None,
                    "input_parameters": {
                        "table": table_info,
                        "columns": columns_info,
                        "chart_type": chart_type,
                        "plan": plan,
                    },
                }

            return {
                "status": "success",
                "chart_path": chart_path,
                "file_path": chart_path,
                "input_parameters": {
                    "table": table_info,
                    "columns": columns_info,
                    "chart_type": chart_type,
                    "plan": plan,
                },
            }

        except Exception as e:
            return {
                "status": "error",
                "error_message": str(e),
                "chart_path": None,
                "file_path": None,
                "input_parameters": {
                    "table": table_info,
                    "columns": columns_info,
                    "chart_type": chart_type,
                },
            }

    def generate_charts_for_report(self, structured_json: Dict[str, Any]) -> Dict[str, Any]:
        """
        Generate all charts for a report based on structured JSON.
        Accepts either 'visualization' or 'data_visualization' blocks.
        """
        # COMMENTO: Genera charts for report.
        print("\n" + "="*80)
        print("CHARTING AGENT: Starting chart generation for report")
        print("="*80 + "\n")

        charts_generated = []
        total_charts = 0
        failed_charts = 0

        sections = structured_json.get("sections", [])

        for section_idx, section in enumerate(sections, 1):
            section_title = section.get("section_title", f"Section {section_idx}")
            print(f"\nProcessing charts for Section {section_idx}: {section_title}")

            subsections = section.get("subsections", [])
            for subsection_idx, subsection in enumerate(subsections, 1):
                subsection_title = subsection.get("subsection_title", f"Subsection {subsection_idx}")

                # Get viz spec (support both field names)
                visualization = subsection.get("visualization") or subsection.get("data_visualization")

                # Skip subsections without visualization data (valid for dynamic templates)
                if visualization is None:
                    continue

                # Skip if visualization is not a dict or is empty
                if not visualization or not isinstance(visualization, dict):
                    continue

                chart_type = visualization.get("chart_type", "")

                # Skip if no chart type specified (valid for dynamic templates - no chart needed)
                if not chart_type or chart_type.lower() in ["none", "n/a", "styled table", ""]:
                    continue

                print(f"  Creating {chart_type} for: {subsection_title}")

                table_info = visualization.get("table", "") or (visualization.get("tables", []) or [""])[0]
                if not table_info:
                    print("    Skipping: No table specified")
                    failed_charts += 1
                    continue

                columns_data = visualization.get("columns", {})
                columns_info = {
                    "time": columns_data.get("time", []) if columns_data else visualization.get("time_columns", []),
                    "categories": columns_data.get("categories", []) if columns_data else visualization.get("category_columns", []),
                    "measures": columns_data.get("measures", []) if columns_data else visualization.get("measure_columns", []),
                }

                has_columns = any([
                    columns_info.get("time"),
                    columns_info.get("categories"),
                    columns_info.get("measures"),
                ])
                if not has_columns:
                    print("    Skipping: No columns defined (time/categories/measures all empty)")
                    failed_charts += 1
                    continue

                content_guidance = "\n".join(subsection.get("content_guidance", []))
                notes = visualization.get("notes", [])
                notes_text = "\n".join(notes) if isinstance(notes, list) else str(notes)
                additional_context = (visualization.get("chart_focus") or "") + (
                    ("\n\n" + content_guidance) if content_guidance else ""
                ) + (("\n\nNotes: " + notes_text) if notes_text else "")

                try:
                    chart_result = self.create_chart(
                        table_info=table_info,
                        columns_info=columns_info,
                        chart_type=chart_type,
                        additional_context=additional_context,
                    )

                    if chart_result.get("status") == "success":
                        chart_path = chart_result.get("file_path") or chart_result.get("chart_path")
                        if chart_path:
                            charts_generated.append({
                                "section_idx": section_idx,
                                "subsection_idx": subsection_idx,
                                "section_title": section_title,
                                "subsection_title": subsection_title,
                                "chart_type": chart_type,
                                "file_path": chart_path,
                                "file_paths": [chart_path] if isinstance(chart_path, str) else chart_path,
                            })
                            total_charts += 1
                            print(f"    Chart created successfully: {chart_path}")
                    else:
                        failed_charts += 1
                        print(f"    Chart creation failed: {chart_result.get('error_message', 'Unknown error')}")

                except Exception as e:
                    failed_charts += 1
                    print(f"    Exception during chart creation: {str(e)}")

        print("\n" + "="*80)
        print("CHART GENERATION SUMMARY:")
        print(f"  Total charts generated: {total_charts}")
        print(f"  Failed charts: {failed_charts}")
        print("="*80 + "\n")

        return {
            "status": "success" if total_charts > 0 else "partial",
            "total_charts_generated": total_charts,
            "failed_charts": failed_charts,
            "charts_generated": charts_generated,
        }


def create_charting_agent() -> ChartingAgent:
    """Factory."""
    # COMMENTO: Crea charting agent.
    return ChartingAgent()


# Quick manual test
if __name__ == "__main__":
    agent = create_charting_agent()
    result = agent.create_chart(
        table_info="T17-Log Incidents",
        columns_info={
            "time": ["Incident_Detection_Date"],
            "categories": ["Crisis_Level_Category"],
            "measures": ["cd_Incid", "Financial_Direct_Damage(Euro)"],
        },
        chart_type="Line chart",
        additional_context="Filter Incident_Detection_Date to 2024. Show trend of incidents and damage."
    )
    print(json.dumps(result, indent=2))
