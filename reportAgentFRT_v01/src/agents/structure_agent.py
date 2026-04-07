from __future__ import annotations
from typing import Dict, Any, List, Optional, Tuple
import os
import json
import difflib
from dotenv import load_dotenv

from langchain_openai import AzureChatOpenAI
from langchain_core.messages import SystemMessage, HumanMessage, AIMessage, ToolMessage

path = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if path not in os.sys.path:
    os.sys.path.insert(0, path)

# Your existing tools (must be importable and have .name / .invoke)
from src.tools.tools import (
    get_attributes_by_table,
    get_table_details,
    analyze_qa_local_schema,
    find_relevant_qa_local_tables,
    get_qa_local_table_details,
    read_qa_local_data,
)

load_dotenv()


# -----------------------
# LLM bootstrap
# -----------------------
def _init_llm() -> AzureChatOpenAI:
    # COMMENTO: Gestisce init llm.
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
        timeout=float(os.getenv("REPORT_AGENT_LLM_TIMEOUT_SECONDS", "180")),
        max_retries=int(os.getenv("REPORT_AGENT_LLM_MAX_RETRIES", "0")),
    )


# -----------------------
# Agent class
# -----------------------
class StructureAgent:
    """
    ReAct-style agent with two modes:
      1) create_structure(...)  -> your original report blueprint output
      2) create_chart_contract(...) -> strict single-table JSON for your charting agent
    """

    def __init__(self):
        # COMMENTO: Inizializza l'istanza.
        self.llm = _init_llm()
        self.tools = [
            find_relevant_qa_local_tables,
            get_attributes_by_table,
            analyze_qa_local_schema,
            get_table_details,
            get_qa_local_table_details,
            read_qa_local_data,
        ]
        self.tool_map = {t.name: t for t in self.tools}
        self.llm_with_tools = self.llm.bind_tools(self.tools)

    @staticmethod
    def _extract_selected_resource(report_brief: str) -> Optional[str]:
        # COMMENTO: Estrae selected resource.
        import re

        match = re.search(r"^Resource:\s*(library::[^\r\n]+|portal::[^\r\n]+|qa_local_all)", report_brief, flags=re.IGNORECASE | re.MULTILINE)
        return match.group(1).strip() if match else None

    # -----------------------
    # ORIGINAL REPORT MODE (unchanged)
    # -----------------------
    def create_structure(
        self,
        report_brief: str,
        years: Optional[str] = None,
        output_language: str = "English",
        max_subject_areas: int = 3,
        max_tables_per_area: int = 5,
        min_table_score: float = 0.65,
        use_default_prompt: bool = True,
    ) -> Dict[str, Any]:
        # COMMENTO: Crea structure.
        try:
            selected_resource = self._extract_selected_resource(report_brief)
            if selected_resource:
                try:
                    if selected_resource == "qa_local_all":
                        preselected = {
                            "selected_resource": selected_resource,
                            "must_use_selected_resource": True,
                            "source_scope": "qa_local_only",
                            "resource_details": self.tool_map["get_table_details"].invoke(selected_resource),
                            "recommended_tables": self.tool_map["find_relevant_qa_local_tables"].invoke(report_brief),
                            "temporal_scope_rule": "Do not introduce years or time windows unless they exist in the QA-local columns or the user explicitly requests them.",
                            "library_retrieval_allowed": True,
                        }
                    else:
                        preselected = {
                            "selected_resource": selected_resource,
                            "must_use_selected_resource": True,
                            "source_scope": "library_or_qa_local_only",
                            "resource_details": self.tool_map["get_table_details"].invoke(selected_resource),
                            "resource_columns": self.tool_map["get_attributes_by_table"].invoke(selected_resource),
                            "temporal_scope_rule": "Do not invent years, periods, or trends if the selected library resource does not contain temporal fields.",
                            "library_retrieval_allowed": True,
                        }
                except Exception as e:
                    preselected = {"selected_resource": selected_resource, "error": str(e)}
            else:
                try:
                    preselected = {
                        "source_scope": "qa_local_and_library_only",
                        "recommended_tables": self.tool_map["find_relevant_qa_local_tables"].invoke(report_brief),
                        "schema_overview": self.tool_map["analyze_qa_local_schema"].invoke({}),
                        "temporal_scope_rule": "Do not introduce years or time windows unless they exist in the selected local data.",
                        "library_retrieval_allowed": True,
                    }
                except Exception as e:
                    preselected = {"error": str(e)}

            # Choose between default comprehensive prompt and dynamic minimal prompt
            if use_default_prompt:
                sys_instructions = self._get_default_prompt_template()
            else:
                sys_instructions = self._get_dynamic_prompt_template()

            # Continue with message creation and ReAct loop
            sys_prompt = SystemMessage(content=sys_instructions)
            pre_context = (
                "PreselectedAreasAndTables (STRICT; use these unless wrong):\n" +
                (json.dumps(preselected, ensure_ascii=False, indent=2) if isinstance(preselected, (dict, list)) else str(preselected))
            )
            human_content = (
                f"REPORT_BRIEF: {report_brief}\n"
                f"TIME_WINDOW: {years or 'Not specified in request'}\n"
                f"OUTPUT_LANGUAGE: {output_language}\n\n"
                f"{pre_context}"
            )
            human = HumanMessage(content=human_content)

            messages: List[Any] = [sys_prompt, human]
            final_text = ""
            max_iterations = max(3, int(os.getenv("REPORT_AGENT_STRUCTURE_MAX_ITERATIONS", "5")))
            print(f"\n🔧 [StructureAgent] Starting ReAct loop...")
            for iteration in range(max_iterations):
                print(f"🔧 [StructureAgent] Iteration {iteration + 1}/{max_iterations}")
                ai = self.llm_with_tools.invoke(messages)
                messages.append(ai)
                calls = getattr(ai, "tool_calls", None)
                if not calls:
                    final_text = ai.content or ""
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
                        result = tool.invoke(args)
                        messages.append(ToolMessage(content=str(result), tool_call_id=tool_id))
                    except Exception as e:
                        messages.append(ToolMessage(content=f"Tool error: {e}", tool_call_id=tool_id))

            print(f"🔧 [StructureAgent] Final structure length: {len(final_text)} chars")
            return {
                "status": "success",
                "report_structure": final_text,
                "input_parameters": {
                    "report_brief": report_brief,
                    "years": years or "Not specified in request",
                    "output_language": output_language,
                    "use_default_prompt": use_default_prompt,
                    "selected_resource": selected_resource or "",
                    "source_scope": preselected.get("source_scope", "") if isinstance(preselected, dict) else "",
                },
            }
        except Exception as e:
            print(f"⚠️ [StructureAgent] Error: {e}")
            return {"status": "error", "error_message": str(e)}

    def _get_default_prompt_template(self) -> str:
        """Returns the comprehensive default prompt template with strict structure requirements."""
        # COMMENTO: Restituisce default prompt template.
        return """
You are a Structure Agent following the ReAct approach. The user prompt may be in English or Italian; handle both.

Objective
Produce a management-ready report blueprint using ONLY:
- the local questionnaire cache used by the QA Competenze experience
- the local QA documents and user library documents used by the QA Libreria experience

Tools (mandatory)
- A STRICT pre-selection of relevant local tables and resources is provided in the message 'PreselectedAreasAndTables'. PRIORITIZE these choices.
- If 'PreselectedAreasAndTables' contains `must_use_selected_resource=true` and a `selected_resource` like `library::file.xlsx`, that resource is authoritative.
- If the selected resource is `qa_local_all`, you MUST choose only curated QA-local questionnaire tables such as `cluster_landscape`, `cluster_subject_profiles`, `subject_cluster_interest_final`, `technology_cluster_bridge`, `questionnaire_fact`, `entity_landscape`, and similar QA-local tables.
- NEVER use enterprise SQL Server tables, data-dictionary subject areas, or `Txx` tables.
- For each selected table, call get_attributes_by_table to obtain exact column names.
- Select exact attribute names following the meaning of the descriptions. Do not invent names.
- Do not introduce years, periods, or time windows unless the chosen local table actually contains temporal columns or the user explicitly requests them.

Depth and expectations
- Each subsection must include 2–3 paragraphs and, when appropriate, 4–6 concise Content Guidance bullets (what to analyze, comparisons to make, definitions, assumptions, business implications).
- Favor a direct and operational style.
- Each subsection must correspond to ONE chart only. If more visualizations are needed, create additional subsections.
- First and last sections should be summary/executive style. They should not contain detailed charts, because they summarize the overall report.

---

### Data and Visualization specifications (mandatory)
For each subsection add the block in the following format using English labels and values suitable for automatic processing.
ATTENTION: This format must be followed exactly to ensure correct chart generation.

Data and Visualization:
- Table: <SINGLE QA-local table name or selected library resource>
- Time columns: <exact column names separated by comma (e.g., "Incident_Detection_Date") or "None" if not applicable>
- Category columns: <exact column names separated by comma (e.g., "Crisis_Level_Category") or "None" if not applicable>
- Measure columns: <exact column names separated by comma (e.g., "cd_Incid") or "None" if not applicable>
- Chart type: <one of [Table | Bar chart | Pie chart | Box plot]>
- Chart focus: <brief phrase (<=15 words) indicating what the chart should highlight>
- Notes: <any join keys, filters, or warnings; otherwise "None">

---

### Rules by Chart Type (mandatory logic)

| Chart Type     | Allowed Time Columns | Allowed Category Columns | Allowed Measure Columns | Explanation                                           |
|----------------|----------------------|--------------------------|-------------------------|-------------------------------------------------------|
| Table          | ✅ Any               | ✅ Any                   | ✅ Any                  | Used for detailed data display, trends over time, correlations, or any tabular data. Most flexible option. |
| Bar chart      | ❌ None              | ✅ Exactly 1             | ✅ 1 measure only       | Used for distribution across categories.              |
| Pie chart      | ❌ None              | ✅ Exactly 1             | ✅ 1 measure only       | Used for share of total (percent composition).        |
| Box plot       | ❌ None              | ✅ Exactly 1             | ✅ Exactly 1 numeric    | Used for distribution spread per category.            |

Notes:
- Do NOT include multiple category columns for Bar/Pie/Box chart types.
- Do NOT include more than 1 measure for Bar/Pie/Box chart types.
- A chart is INVALID if it violates these limits.
- Table is the most flexible option and can handle any combination of columns.
- The Structure Agent must choose the correct chart type automatically based on data roles:
  * time-based trends → Table
  * correlations or multiple measures → Table
  * single category + measure → Bar chart or Pie chart
  * measure + category, measuring spread → Box plot

---

### CRITICAL rules for the block:
- Insert EXACTLY one main table per subsection (no lists, no multiple schemas).
- EVERY subsection must have at least one measure column (mandatory).
- Do NOT mix columns from different tables; if necessary, explain joins in Notes.
- Report attribute names EXACTLY as returned by get_attributes_by_table (no aliases, no paraphrasing).
- Do NOT use schema prefixes (e.g., use "Crisis_Level_Category" not "dbo.Crisis_Level_Category").
- Use "None" when a column type is not applicable (e.g., no time or category).
- If column names contain special characters (parentheses, dashes, spaces), keep them exactly.
- The Chart focus should guide the charting agent (e.g., "Distribution of incidents by crisis level").
- Valid chart types are: Table, Bar chart, Pie chart, Box plot. Do NOT use "Dashboard" or other types.
- Do NOT include SQL queries, implementation details, or technical notes in the output. Keep the structure business-focused.
- Do NOT add sections like "If you want, I can provide SQL..." or "Additional implementation notes". The structure should be final and ready for report generation.

---

### Output format (strict)

# Report Title

## Section 1 – Executive Summary

paragraph 1: overview of the report scope and objectives
paragraph 2: key findings and high-level insights
paragraph 3: guidance on how to use this report

(NO subsections, NO Content Guidance, NO Data and Visualization for this section)

---

## Section N – Middle Section Name

### N.1 Subsection Name

paragraph 1
paragraph 2
Content Guidance (bullets; 4–6 items):

- [...]
- [...]
- [...]
- [...]

Data and Visualization:
- Table: cluster_landscape
- Time columns: None
- Category columns: cluster_label
- Measure columns: subject_count
- Chart type: Bar chart
- Chart focus: Distribuzione dei soggetti per cluster
- Notes: None

---

## Section Z – Recommendations

paragraph 1: summary of recommended actions based on the analyses
paragraph 2: prioritized next steps and quick wins
paragraph 3: data quality improvements and monitoring suggestions

(NO subsections, NO Content Guidance, NO Data and Visualization for this section)

---

### Section suggestions (if user doesn't provide direction)
1. Executive Summary – KPIs and key findings: IMPORTANT: This section must NOT have subsections. Write 2-3 paragraphs directly under the section heading providing an overview and key findings summary. NO Data & Visualization block needed.
2. Cluster Priorities – technologies, clusters, and recurring priorities
3. Cross-Entity Common Themes – shared needs, barriers, expected results, collaboration signals
4. Subject Profiles – recurring entity patterns and notable differences
5. Evidence from Documents – confirmations or contradictions from QA/local library documents
6. Recommendations – actions, quick wins, risks: IMPORTANT: This section must NOT have subsections. Write 2-3 paragraphs directly under the section heading with actionable recommendations. NO Data & Visualization block needed.

---

### Pre-output checks (MANDATORY)

Before finalizing output:
- CRITICAL: The FIRST section (Executive Summary) and LAST section (Recommendations/Conclusions) must NOT have subsections. Write 2-3 overview/summary paragraphs directly under the section heading. Do NOT add "Data and Visualization" blocks for these sections.
- For all OTHER sections (middle sections): Each subsection MUST include both Content Guidance bullets and a Data and Visualization block.
- Verify that table and column names exist via get_attributes_by_table; otherwise indicate closest match in Notes.
- Ensure all table selections stay inside the local questionnaire/library perimeter.
- Ensure chart type follows the data-role rules above:
  * time-based trends → Table
  * correlations or multiple measures → Table
  * single category + measure → Bar or Pie chart
  * measure spread by category → Box plot
- Verify that each Data and Visualization block contains:
  * Exactly 1 table name
  * At least 1 measure column
  * Valid chart type per rules

### CRITICAL: What NOT to include (MANDATORY)
- Do NOT include SQL queries in the output
- Do NOT add "Additional implementation notes and best practices"
- Do NOT add "Join recommendations for reporting"
- Do NOT add "Output KPIs to produce from this section"
- Do NOT add "If you want, I can provide..."
- Do NOT add technical details like "Compute maintenance duration as difference..."
- Do NOT add data quality check instructions
- Keep the Notes field brief and business-focused only
- The structure must be clean and ready for business presentation
  * Valid number of columns per chart type (no multiple categories, no extra measures)
- Avoid duplicating the same KPIs across sections.
- Follow the required format EXACTLY (no prefixes, no invented names).
- Always write the entire output in the language specified by OUTPUT_LANGUAGE.
- Never mention unsupported years such as 2023-2024 unless those years are explicitly present in the chosen local data.
"""

    def _get_dynamic_prompt_template(self) -> str:
        """Returns a flexible minimal prompt that adapts to user's custom structure."""
        # COMMENTO: Restituisce dynamic prompt template.
        return """
You are a Structure Agent following the ReAct approach. The user prompt may be in English or Italian; handle both.

Objective:
Create a flexible report structure based on the user's requirements. The structure can be short or detailed, as the user prefers. The key requirement is that it must produce valid JSON that can be processed by charting and reporting agents.

Tools (mandatory):
- A pre-selection of relevant QA-local tables and local library resources is provided in 'PreselectedAreasAndTables'. Use these as guidance.
- Call get_attributes_by_table to obtain exact column names for selected tables.
- Select exact attribute names following the meaning of the descriptions (time/category/measure).
- Stay strictly inside the local questionnaire and library scope.
- Never use enterprise SQL tables or data-dictionary subject areas.
- Never invent years or time windows if the selected data has no temporal columns.

Core Requirements:
- Create sections and subsections based on user's request (can be minimal or comprehensive)
- Each subsection that needs visualization MUST include a "Data and Visualization" block
- Follow the JSON schema format strictly

Data and Visualization Format (MANDATORY for subsections with charts):
- Table: <SINGLE QA-local table name or selected library resource>
- Time columns: <exact column names or "None">
- Category columns: <exact column names or "None">
- Measure columns: <exact column names (REQUIRED - at least one)>
- Chart type: <one of [Table | Bar chart | Pie chart | Box plot]>
- Chart focus: <brief description of what the chart shows>
- Notes: <filters, joins, or warnings; otherwise "None">

Chart Type Rules:
| Chart Type     | Time | Categories | Measures |
|----------------|------|-----------|----------|
| Table          | ✅   | ✅         | ✅       |
| Bar chart      | ❌   | ✅ 1      | ✅ 1     |
| Pie chart      | ❌   | ✅ 1      | ✅ 1     |
| Box plot       | ❌   | ✅ 1      | ✅ 1     |

Note: Table is the most flexible option and can display any combination of time, categories, and measures.

Output Format:
# Report Title

## Section 1 – [Section Name]
[Paragraphs as needed - can be brief]

### 1.1 [Subsection Name] (if needed)
[Paragraphs - can be 1-2 brief paragraphs]

Content Guidance (if appropriate):
- [Key points to analyze]

Data and Visualization:
- Table: [table name]
- Time columns: [columns or None]
- Category columns: [columns or None]
- Measure columns: [columns - REQUIRED]
- Chart type: [type]
- Chart focus: [what to show]
- Notes: [any notes or None]

Critical Rules:
- Each Data and Visualization block must have exactly 1 table
- Each Data and Visualization block must have at least 1 measure column
- Use exact column names from get_attributes_by_table
- No schema prefixes
- Chart type must match the data role rules above
- Structure can be flexible based on user needs - can be short and focused or comprehensive

CRITICAL - What NOT to Include:
- Do NOT include SQL queries in the structure
- Do NOT add "Additional implementation notes and best practices"
- Do NOT add "Join recommendations for reporting"
- Do NOT add "Output KPIs to produce from this section"
- Do NOT add "If you want, I can provide..."
- Do NOT add technical implementation details
- Keep Notes field brief and business-focused only
- The structure must be clean and ready for business presentation
"""

    # -----------------------
    # CHART-CONTRACT MODE (new)
    # -----------------------
    # ---- helpers
    @staticmethod
    def _is_time(dtype: str) -> bool:
        # COMMENTO: Verifica se time.
        d = (dtype or "").lower()
        return any(k in d for k in ["date", "time", "timestamp", "datetime"])

    @staticmethod
    def _is_numeric(dtype: str) -> bool:
        # COMMENTO: Verifica se numeric.
        d = (dtype or "").lower()
        return any(k in d for k in ["int", "bigint", "float", "double", "decimal", "numeric", "real"])

    @staticmethod
    def _is_boolean(dtype: str) -> bool:
        # COMMENTO: Verifica se boolean.
        d = (dtype or "").lower()
        return ("bool" in d) or ("bit" in d)

    def _columns_by_table(self, table_name: str) -> List[Dict[str, Any]]:
        """
        Fetch exact column metadata via your tool.
        Expected tool result example per row:
          {"Attribute Name": "Incident_Detection_Date", "Data Type": "DATE", "Description": "..."}
        """
        # COMMENTO: Gestisce columns by table.
        cols: List[Dict[str, Any]] = []
        if not table_name:
            return cols
        try:
            res = self.tool_map["get_attributes_by_table"].invoke({"table_name": table_name})
        except Exception as e:
            return cols
        if isinstance(res, list):
            for r in res:
                name = r.get("Attribute Name") or r.get("name") or r.get("column") or ""
                dtype = (r.get("Data Type") or r.get("type") or "").lower()
                if name:
                    cols.append({"name": name, "type": dtype, "raw": r})
        return cols

    def _pick_time(self, cols: List[Dict[str, Any]], query_hint: str = "") -> Optional[str]:
        # COMMENTO: Gestisce pick time.
        prefs = [
            "incident_detection_date",
            "created_at",
            "opened_at",
            "incident_open_date",
            "event_time",
            "date",
        ]
        q = (query_hint or "").lower()
        if "resolved" in q or "resolution" in q or "close" in q:
            prefs = ["resolved_at", "incident_close_date", "resolution_date"] + prefs
        time_cols = {c["name"].lower(): c["name"] for c in cols if self._is_time(c["type"])}
        for p in prefs:
            if p in time_cols:
                return time_cols[p]
        for c in cols:
            if self._is_time(c["type"]):
                return c["name"]
        return None

    def _pick_measures(self, cols: List[Dict[str, Any]], requested: List[str]) -> List[str]:
        # Keep requested if numeric/bool
        # COMMENTO: Gestisce pick measures.
        index = {c["name"].lower(): c for c in cols}
        out: List[str] = []
        for r in requested:
            meta = index.get((r or "").lower())
            if meta and (self._is_numeric(meta["type"]) or self._is_boolean(meta["type"])):
                out.append(meta["name"])
        if out:
            return out
        # fallback (score by name hints)
        hints = ("count", "cnt", "num", "amount", "amt", "euro", "damage", "cost", "duration", "minutes", "score")
        scored: List[Tuple[int, str]] = []
        for c in cols:
            if self._is_numeric(c["type"]) or self._is_boolean(c["type"]):
                score = sum(1 for h in hints if h in c["name"].lower())
                scored.append((score, c["name"]))
        scored.sort(reverse=True)
        return [n for _, n in scored[:2]]

    @staticmethod
    def _coerce_chart_type(chart_type: str, has_time: bool) -> str:
        # COMMENTO: Gestisce coerce chart type.
        allowed = {
            "line chart",
            "bar chart",
            "pie chart",
            "scatter plot",
            "heatmap",
            "box plot",
            "stacked bar chart",
            "grouped bar chart",
        }
        ct = (chart_type or "").strip().lower()
        if ct not in allowed:
            ct = "line chart" if has_time else "bar chart"
        return ct

    # ---- main method
    def create_chart_contract(
        self,
        query_text: str,
        output_language: str = "English",
        default_chart_type: str = "line chart",
    ) -> Dict[str, Any]:
        """
        Produces a strict, single-table contract that your charting agent can call directly:
          agent.create_chart(table_info=..., columns_info=..., chart_type=..., additional_context=...)
        """
        # COMMENTO: Crea chart contract.
        try:
            # 1) ReAct shortlisting with tools
            sys_instructions = """
You are a Structure Agent operating in "chart-contract" mode.

Goal
Return a STRICT JSON object for a single chart using ONE table only.

Tools usage (mandatory)
- Determine the most relevant subject area first using list_subject_areas.
- Retrieve and analyze ALL tables' descriptions in that area with get_subject_area_tables.
- Shortlist candidates using find_relevant_tables(search_terms, subject_area=<picked area>).
- For each shortlisted table, call get_attributes_by_table to read EXACT column names and data types.
- Select exactly one table and only columns from that table. Do not invent names.

Output schema (must be valid JSON, no extra text):
{
  "table_info": "<ONE table name exactly as in dictionary, no schema prefix>",
  "columns_info": {
    "time": ["<0 or 1 column name>"],
    "measures": ["<>=1 numeric/boolean columns>"]
  },
  "chart_type": "<one of [Line chart | Bar chart | Pie chart | Scatter plot | Heatmap | Box plot | Stacked bar chart | Grouped bar chart]>",
  "additional_context": "<<=150 chars guiding what to highlight>",
  "confidence": <float 0..1>,
  "rationale": "<<=200 chars why these columns fit the question>"
}

Constraints
- One table only.
- Column names MUST be copied exactly from get_attributes_by_table.
- Ensure the chosen table belongs to the selected subject area (sbj_Area) and is justified by its Table_Description.
- Prefer a time column if the question asks about trends/over time.
- Prefer numeric/boolean for measures; drop non-numeric.
- If unsure, pick the safest valid columns and reduce confidence.
"""
            sys_prompt = SystemMessage(content=sys_instructions)
            human = HumanMessage(content=f"QUESTION: {query_text}\nOUTPUT_LANGUAGE: {output_language}")
            messages: List[Any] = [sys_prompt, human]

            ai = self.llm_with_tools.invoke(messages)
            messages.append(ai)
            calls = getattr(ai, "tool_calls", None) or []
            for call in calls:
                name = call.get("name")
                args = call.get("args") or {}
                tool = self.tool_map.get(name)
                if tool:
                    try:
                        result = tool.invoke(args)
                    except Exception as e:
                        result = f"Tool error: {e}"
                    messages.append(ToolMessage(content=str(result), tool_call_id=call.get("id", "")))

            # 2) Ask for final JSON
            ai = self.llm_with_tools.invoke(messages)
            raw = ai.content or "{}"

            try:
                proposal = json.loads(raw)
            except Exception:
                # one retry asking for ONLY JSON
                retry = HumanMessage(content="Return ONLY the JSON object per schema. No prose.")
                ai2 = self.llm_with_tools.invoke(messages + [retry])
                try:
                    proposal = json.loads(ai2.content or "{}")
                except Exception:
                    proposal = {}

            # 3) Validate/repair with real schema
            table = (proposal.get("table_info") or "").strip()
            chart_type = (proposal.get("chart_type") or default_chart_type).strip()
            additional_context = (proposal.get("additional_context") or "").strip()[:150]
            conf = float(proposal.get("confidence") or 0.5)
            rationale = (proposal.get("rationale") or "").strip()[:200]
            col_info = proposal.get("columns_info") or {}
            req_time = col_info.get("time") or []
            req_meas = col_info.get("measures") or []

            # Fallback for table from find_relevant_tables
            if not table:
                frt = self.tool_map["find_relevant_tables"].invoke({"query": query_text})
                if isinstance(frt, list) and frt:
                    table = frt[0]
                    conf *= 0.85

            cols_meta = self._columns_by_table(table)
            if not cols_meta:
                return {
                    "status": "error",
                    "error_message": f"Could not fetch columns for table '{table}'",
                }

            name_set = {c["name"] for c in cols_meta}
            lower_map = {c["name"].lower(): c["name"] for c in cols_meta}

            def _closest(name: str) -> Optional[str]:
                # COMMENTO: Gestisce closest.
                if not name:
                    return None
                m = difflib.get_close_matches(name.lower(), list(lower_map.keys()), n=1, cutoff=0.8)
                return lower_map[m[0]] if m else None

            # Validate time
            time_col: Optional[str] = None
            if req_time:
                cand = req_time[0]
                if cand in name_set:
                    meta = next(c for c in cols_meta if c["name"] == cand)
                    if self._is_time(meta["type"]):
                        time_col = cand
            if not time_col and req_time:
                cand = _closest(req_time[0])
                if cand:
                    meta = next(c for c in cols_meta if c["name"] == cand)
                    if self._is_time(meta["type"]):
                        time_col = cand
                        conf *= 0.95
            if not time_col:
                # heuristic pick
                picked = self._pick_time(cols_meta, query_text)
                if picked:
                    time_col = picked
                    conf *= 0.9

            # Validate measures
            measures: List[str] = []
            for m in req_meas:
                if m in name_set:
                    meta = next(c for c in cols_meta if c["name"] == m)
                    if self._is_numeric(meta["type"]) or self._is_boolean(meta["type"]):
                        measures.append(m)
            if not measures:
                # fuzzy salvage
                for m in req_meas:
                    cand = _closest(m)
                    if cand:
                        meta = next(c for c in cols_meta if c["name"] == cand)
                        if self._is_numeric(meta["type"]) or self._is_boolean(meta["type"]):
                            measures.append(cand)
                            conf *= 0.95
            if not measures:
                measures = self._pick_measures(cols_meta, requested=req_meas)
                conf *= 0.9 if measures else 0.7

            if not measures:
                return {
                    "status": "error",
                    "error_message": f"No valid numeric/boolean measures found in table '{table}'.",
                    "suggestion": "Choose at least one numeric or boolean column as a measure.",
                }

            ct = self._coerce_chart_type(chart_type, has_time=bool(time_col))

            contract = {
                "table_info": table,
                "columns_info": {
                    "time": [time_col] if time_col else [],
                    "measures": measures,
                },
                "chart_type": ct,
                "additional_context": additional_context or (
                    ("Trend over time for " + ", ".join(measures)) if time_col
                    else ("Distribution for " + ", ".join(measures))
                ),
                "confidence": round(max(0.0, min(conf, 0.99)), 2),
                "rationale": rationale or f"Selected {table}; time={time_col or 'none'}; measures={', '.join(measures)}.",
            }
            return {"status": "success", "chart_contract": contract, "input": {"query_text": query_text}}

        except Exception as e:
            return {"status": "error", "error_message": str(e)}


# -----------------------
# Factory (kept for compatibility)
# -----------------------
def create_structure_agent() -> StructureAgent:
    # COMMENTO: Crea structure agent.
    return StructureAgent()


# -----------------------
# Minimal usage examples (optional)
# -----------------------
if __name__ == "__main__":
    agent = create_structure_agent()

    # 1) Report blueprint (existing behavior)
    resp_report = agent.create_structure(
        report_brief="give me information on the assets and projects",
        years="2024-2025",
        output_language="English",
    )
    print(resp_report["status"])
    print(resp_report.get("report_structure", "")[:800], "...")

    # 2) Chart contract (new behavior) -> plugdirectly into your charting agent
    resp_chart = agent.create_chart_contract(
        query_text="information about assets and risks of the assets"
    )
    if resp_chart["status"] == "success":
        c = resp_chart["chart_contract"]
        # result = your_chart_agent.create_chart(
        #     table_info=c["table_info"],
        #     columns_info=c["columns_info"],
        #     chart_type=c["chart_type"],
        #     additional_context=c["additional_context"],
        # )
        print(json.dumps(c, indent=2))
    else:
        print(resp_chart["error_message"])
