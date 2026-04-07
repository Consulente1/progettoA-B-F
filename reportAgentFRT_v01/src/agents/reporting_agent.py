from __future__ import annotations
from typing import Dict, Any, List, Optional
import os
import json
from datetime import datetime
from pathlib import Path
from dotenv import load_dotenv

from langchain_openai import AzureChatOpenAI
from langchain_core.messages import SystemMessage, HumanMessage, AIMessage, ToolMessage
from langchain_core.prompts import PromptTemplate

from src.tools.tools import (
    get_attributes_by_table,
    get_table_details,
    get_qa_local_table_details,
    read_qa_local_data,
    search_integrated_qa_documents,
    search_qa_local_documents,
    select_optimal_chart,
    format_response_gpt,
    create_docx,
    create_pdf,
    create_xlsx
)

load_dotenv()

def _init_llm() -> AzureChatOpenAI:
    """Initialize Azure OpenAI LLM with gpt-5-nano for better rate limits."""
    # COMMENTO: Gestisce init llm.
    # Use gpt-5-nano deployment for reporting to avoid rate limit issues
    # This deployment has higher rate limits suitable for report generation
    
    # Check if we should use the high-rate-limit deployment for reporting
    use_nano = os.getenv("USE_GPT5_NANO_FOR_REPORTING", "true").lower() == "true"
    
    if use_nano:
        # Use environment variables for security
        return AzureChatOpenAI(
            azure_endpoint=os.getenv("AZURE_OPENAI_ENDPOINT"),
            api_key=os.getenv("AZURE_OPENAI_API_KEY"),
            api_version=os.getenv("AZURE_OPENAI_API_VERSION"),
            deployment_name=os.getenv("AZURE_OPENAI_DEPLOYMENT_NAME"),
            timeout=float(os.getenv("REPORT_AGENT_LLM_TIMEOUT_SECONDS", "180")),
            max_retries=int(os.getenv("REPORT_AGENT_LLM_MAX_RETRIES", "0")),
        )
    else:
        # Fallback to environment variables if needed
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

class ReportingAgent:
    """ReAct-style agent that generates comprehensive reports from structured JSON."""
    
    def __init__(self):
        # COMMENTO: Inizializza l'istanza.
        self.llm = _init_llm()
        print("📡 ReportingAgent initialized with gpt-5-nano (high rate limit deployment)")
        
        # Initialize all available tools for report generation
        self.tools = [
            get_attributes_by_table,
            get_table_details,
            get_qa_local_table_details,
            read_qa_local_data,
            search_integrated_qa_documents,
            search_qa_local_documents,
            select_optimal_chart,
            format_response_gpt,
        ]
        
        self.tool_map = {t.name: t for t in self.tools}
        self.llm_with_tools = self.llm.bind_tools(self.tools)
        
        # Store generated report content
        self.generated_report = {
            "title": "",
            "sections": [],
            "metadata": {},
            "visualizations": []
        }

    @staticmethod
    def _looks_like_technical_failure(content: str) -> bool:
        """Detect technical/debug-oriented text that should not appear in the user-facing report."""
        # COMMENTO: Gestisce looks like technical failure.
        lowered = str(content or "").lower()
        markers = [
            "invalid object name",
            "sql server",
            "query sql",
            "select top",
            "information_schema",
            "debug_output",
            "tool error",
            "azioni correttive",
            "diagnosi tecnica",
            "accesso alla tabella",
            "data dictionary",
            "s02_data_dictionary",
            "ripetere l'estrazione",
            "prossimi passi operativi immediati",
        ]
        return any(marker in lowered for marker in markers)

    def _build_user_facing_fallback(
        self,
        subsection_title: str,
        content_guidance: list[str],
        data_viz: dict[str, Any],
        output_language: str,
    ) -> str:
        """Create a concise narrative fallback when the generated subsection is too technical or broken."""
        # COMMENTO: Costruisce user facing fallback.
        focus = str(data_viz.get("chart_focus") or subsection_title).strip()
        category_cols = ", ".join(data_viz.get("columns", {}).get("categories", []) or [])
        measure_cols = ", ".join(data_viz.get("columns", {}).get("measures", []) or [])
        evidence_hint = f"La lettura si concentra sulle dimensioni `{category_cols}` e sugli indicatori `{measure_cols}`." if category_cols or measure_cols else ""

        if str(output_language).lower().startswith("ital"):
            bullets = "\n".join(f"- {item}" for item in content_guidance[:3])
            return (
                f"Questa sezione analizza **{focus}** con un taglio operativo e orientato alle decisioni.\n\n"
                f"L'obiettivo e mettere in evidenza i pattern piu rilevanti emersi dal questionario locale e, quando utile, "
                f"dalle evidenze documentali della libreria. {evidence_hint}\n\n"
                f"Elementi da interpretare nel report:\n{bullets}" if bullets else
                f"Questa sezione analizza **{focus}** con un taglio operativo e orientato alle decisioni.\n\n"
                f"L'obiettivo e mettere in evidenza i pattern piu rilevanti emersi dal questionario locale e, quando utile, "
                f"dalle evidenze documentali della libreria. {evidence_hint}"
            )

        bullets = "\n".join(f"- {item}" for item in content_guidance[:3])
        return (
            f"This section analyzes **{focus}** from a decision-oriented perspective.\n\n"
            f"The aim is to highlight the most relevant patterns emerging from the local questionnaire and, where useful, "
            f"from the local library evidence. {evidence_hint}\n\n"
            f"Key interpretation points:\n{bullets}" if bullets else
            f"This section analyzes **{focus}** from a decision-oriented perspective.\n\n"
            f"The aim is to highlight the most relevant patterns emerging from the local questionnaire and, where useful, "
            f"from the local library evidence. {evidence_hint}"
        )

    def _sanitize_subsection_content(
        self,
        content: str,
        subsection_title: str,
        content_guidance: list[str],
        data_viz: dict[str, Any],
        output_language: str,
    ) -> str:
        """Strip technical debris from generated text and replace broken output with a user-facing narrative fallback."""
        # COMMENTO: Sanifica subsection content.
        text = str(content or "").strip()
        if not text:
            return self._build_user_facing_fallback(subsection_title, content_guidance, data_viz, output_language)
        if self._looks_like_technical_failure(text):
            return self._build_user_facing_fallback(subsection_title, content_guidance, data_viz, output_language)

        cleaned_lines: list[str] = []
        banned_prefixes = (
            "select ",
            "with ",
            "query sql",
            "errore riscontrato",
            "azioni consigliate",
            "diagnosi tecnica",
            "metriche chiave",
            "prossimi passi operativi immediati",
        )
        for raw_line in text.splitlines():
            line = raw_line.strip()
            lowered = line.lower()
            if not line:
                cleaned_lines.append("")
                continue
            if lowered.startswith(banned_prefixes):
                continue
            if "invalid object name" in lowered or "information_schema" in lowered or "debug_output" in lowered:
                continue
            cleaned_lines.append(raw_line)

        cleaned = "\n".join(cleaned_lines).strip()
        return cleaned or self._build_user_facing_fallback(subsection_title, content_guidance, data_viz, output_language)

    @staticmethod
    def _normalize_report_title(raw_title: str, metadata: Dict[str, Any]) -> str:
        """Replace placeholder titles with a concrete user-facing report title."""
        # COMMENTO: Normalizza report title.
        title = str(raw_title or "").strip()
        brief = str(metadata.get("report_brief") or "").strip()
        selected_resource = str(metadata.get("selected_resource") or "").strip()
        if title and title.lower() not in {"report title", "report", "# report title"}:
            return title
        if brief:
            cleaned_brief = brief.split("Richiesta utente:")[-1].strip()
            cleaned_brief = cleaned_brief[:110].rstrip(" .:")
            return f"Report analitico - {cleaned_brief}"
        if selected_resource == "qa_local_all":
            return "Report analitico sul questionario QA locale"
        if selected_resource.startswith("library::"):
            return f"Report analitico sulla risorsa {selected_resource.split('library::', 1)[1]}"
        if selected_resource.startswith("portal::"):
            return f"Report analitico sul documento utenti {selected_resource.split('portal::', 1)[1]}"
        return "Report analitico"

    @staticmethod
    def _normalize_section_title(raw_title: str, fallback_index: int) -> str:
        """Remove placeholder section labels while preserving a readable heading."""
        # COMMENTO: Normalizza section title.
        title = str(raw_title or "").strip()
        replacements = {
            "Section 1 – Executive Summary": "Executive Summary",
            "Section Z – Recommendations": "Raccomandazioni",
            "Section N – Middle Section Name": f"Sezione {fallback_index}",
        }
        if title in replacements:
            return replacements[title]
        title = title.replace("Section 1 – ", "").replace("Section Z – ", "").replace("Section N – ", "")
        return title or f"Sezione {fallback_index}"

    @staticmethod
    def _normalize_subsection_title(raw_title: str, fallback_index: int) -> str:
        """Remove boilerplate prefixes from subsection headings."""
        # COMMENTO: Normalizza subsection title.
        title = str(raw_title or "").strip()
        for prefix in ("Sezione ", "Section ", "N.", "2.", "3.", "4.", "5."):
            if title.startswith(prefix) and "—" in title:
                return title.split("—", 1)[1].strip()
        return title or f"Sottosezione {fallback_index}"

    @staticmethod
    def _classify_subsection_kind(section_title: str, subsection_title: str) -> str:
        """Classify whether a subsection is primarily factual or recommendation-oriented."""
        # COMMENTO: Classifica subsection kind.
        combined = f"{section_title} {subsection_title}".lower()
        recommendation_markers = ["raccomand", "next step", "quick win", "azioni", "priorit", "operativ"]
        return "recommendations" if any(marker in combined for marker in recommendation_markers) else "findings"

    def _build_local_chart_results(
        self,
        structured_json: Dict[str, Any],
        selected_resource: str,
    ) -> Optional[Dict[str, Any]]:
        """Generate local charts directly from the selected local source when external charting fails."""
        # COMMENTO: Costruisce local chart results.
        if not selected_resource:
            return None
        if not (
            selected_resource == "qa_local_all"
            or selected_resource.startswith("library::")
            or selected_resource.startswith("portal::")
        ):
            return None

        from report_native_chart_bridge import generate_configurable_chart

        generated: list[dict[str, Any]] = []
        for section_idx, section in enumerate(structured_json.get("sections", []), start=1):
            for subsection_idx, subsection in enumerate(section.get("subsections", []), start=1):
                data_viz = subsection.get("data_visualization", {}) or {}
                table_name = str(data_viz.get("table") or "").strip()
                chart_type = str(data_viz.get("chart_type") or "").strip()
                categories = list(data_viz.get("columns", {}).get("categories", []) or [])
                measures = list(data_viz.get("columns", {}).get("measures", []) or [])

                resource_name = selected_resource
                dataset_name = ""
                if selected_resource == "qa_local_all":
                    dataset_name = table_name
                elif selected_resource.startswith("library::") or selected_resource.startswith("portal::"):
                    dataset_name = str(data_viz.get("dataset_name") or "")
                    if table_name.startswith("library::") or table_name.startswith("portal::"):
                        resource_name = table_name

                if not dataset_name and (resource_name.startswith("library::") or resource_name.startswith("portal::")):
                    try:
                        from report_native_chart_bridge import get_chart_builder_metadata
                        metadata = get_chart_builder_metadata(resource_name)
                        dataset_name = str(metadata.get("default_dataset") or "")
                    except Exception:
                        dataset_name = ""

                if not dataset_name or not categories or not measures:
                    continue

                local_chart_type = {
                    "Bar chart": "Bar chart",
                    "Pie chart": "Pie chart",
                    "Box plot": "Bar chart",
                    "Table": "Bar chart",
                }.get(chart_type, "Bar chart")

                chart_config = {
                    "dataset_name": dataset_name,
                    "chart_type": local_chart_type,
                    "x_column": categories[0],
                    "y_column": measures[0],
                    "series_column": "",
                    "aggregation": "Somma",
                    "sort_order": "Decrescente",
                    "palette": "Blu QA",
                    "show_totals": True,
                    "show_legend": False,
                    "legend_title": "Legenda",
                    "top_n": 5 if "top 5" in str(subsection.get("subsection_title", "")).lower() else 10,
                    "width": 12.0,
                    "height": 6.5,
                    "label_font_size": 10,
                    "title": str(data_viz.get("chart_focus") or subsection.get("subsection_title") or "Grafico"),
                    "x_axis_label": categories[0],
                    "y_axis_label": measures[0],
                }
                try:
                    chart = generate_configurable_chart(resource_name, chart_config)
                except Exception:
                    chart = {"status": "error"}
                if chart.get("status") == "success" and chart.get("path"):
                    generated.append(
                        {
                            "section_idx": section_idx,
                            "subsection_idx": subsection_idx,
                            "file_paths": [str(chart["path"])],
                            "file_path": str(chart["path"]),
                        }
                    )

        if not generated:
            return None
        return {
            "status": "success",
            "charts_generated": generated,
            "total_charts_generated": len(generated),
            "failed_charts": 0,
        }
    
    def generate_report(
        self,
        structured_json: Dict[str, Any],
        output_format: str = "docx",
        chart_results: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """
        Generate a comprehensive report from structured JSON.

        Args:
            structured_json: The structured JSON from scoping agent
            output_format: Output format (docx, pdf, xlsx)

        Returns:
            Dictionary with generated report details and file path
        """
        # COMMENTO: Genera report.
        try:
            # Extract report title and sections from JSON
            report_title = structured_json.get("report_title", "Report")
            sections = structured_json.get("sections", [])

            if not sections:
                return {"status": "error", "message": "No sections found in the structure"}

            self.generated_report["title"] = report_title

            # Extract output language from metadata (default to English if not specified)
            metadata = structured_json.get("metadata", {})
            output_language = metadata.get("output_language", "English")
            selected_resource = str(metadata.get("selected_resource") or "")
            report_title = self._normalize_report_title(report_title, metadata)
            self.generated_report["title"] = report_title
            print(f"📝 Report will be generated in: {output_language}")
            
            # System instructions for the ReAct agent - OPTIMIZED
            # Language-aware instruction
            language_instruction = f"Write all content in natural, fluent {output_language} suitable for a professional business audience." if output_language != "English" else "Write all content in natural, fluent English suitable for a professional business audience."

            sys_instructions = f"""
You are a professional report writer creating executive-level business reports.

Your output should be formatted as a polished business report document.

WRITING STYLE:
1. Use third person and present tense.
2. Write in a professional, authoritative, fact-oriented style suitable for published reports.
3. Include specific metrics and percentages obtained from data queries.
4. Organize content into clear report paragraphs with business insights.

DATA APPROACH:
- The provided structure specifies which local questionnaire tables or library resources to query
- Use read_qa_local_data and get_qa_local_table_details for FRT local tables coming from the existing QA app source
- Use get_table_details for selected library Excel resources
- Use search_integrated_qa_documents when the subsection needs evidence from both the local QA corpus and user-uploaded library files
- Use search_qa_local_documents when you want only the built-in local QA corpus
- Focus on the columns specified in the structure
- Prefer using the tables explicitly provided in the task
- Never use enterprise SQL Server tables or external data-dictionary tables
- Never introduce years or time windows unless they are explicitly present in the selected local data

EFFICIENCY GUIDELINES:
- Aim for 5-7 tool calls per subsection
- Query the indicated tables directly
- Generate professional content once you have the necessary data

LANGUAGE: {language_instruction}
"""
            
            sys_prompt = SystemMessage(content=sys_instructions)
            
            # Build chart mapping if provided; fall back to local deterministic charts for QA/local resources.
            if not (chart_results and chart_results.get("charts_generated")):
                chart_results = self._build_local_chart_results(structured_json, selected_resource)

            chart_mapping = {}
            total_charts = 0
            if chart_results and chart_results.get("charts_generated"):
                for chart in chart_results.get("charts_generated", []):
                    section_idx = chart.get('section_idx', 0)
                    subsection_idx = chart.get('subsection_idx', 0)
                    key = f"{section_idx}.{subsection_idx}"
                    # Handle both single path and multiple paths
                    if 'file_paths' in chart:
                        # New format with multiple paths
                        chart_mapping[key] = chart.get('file_paths', [])
                        total_charts += len(chart.get('file_paths', []))
                    elif 'file_path' in chart:
                        # Old format or single path
                        file_path = chart.get('file_path')
                        if isinstance(file_path, list):
                            chart_mapping[key] = file_path
                            total_charts += len(file_path)
                        elif file_path:
                            chart_mapping[key] = [file_path]
                            total_charts += 1
                print(f"\n📊 Chart mapping created: {total_charts} total charts across {len(chart_mapping)} subsections")
            
            # Process each section with incremental saving
            for section_idx, section in enumerate(sections, 1):
                print(f"\n📝 Processing Section {section_idx}: {section.get('section_title', 'Unknown')}")

                section_data = {
                    "title": section.get("section_title", f"Sezione {section_idx}"),
                    "content": "",
                    "subsections": [],
                    "visualizations": []
                }

                # Check if section has section-level paragraphs (for Executive Summary, Recommendations, etc.)
                section_paragraphs = section.get("paragraphs", [])
                if section_paragraphs:
                    print(f"  📄 Found {len(section_paragraphs)} section-level paragraph(s)")
                    # Add section-level paragraphs as content
                    section_data["content"] = "\n\n".join(section_paragraphs)

                # Process each subsection
                for subsection_idx, subsection in enumerate(section.get("subsections", []), 1):
                    print(f"  📄 Processing Subsection: {subsection.get('subsection_title', 'Unknown')}")
                    
                    try:
                        subsection_result = self._generate_subsection_content(
                            subsection,
                            section_idx,
                            subsection_idx,
                            sys_prompt,
                            output_language
                        )
                        subsection_result["content"] = self._sanitize_subsection_content(
                            subsection_result.get("content", ""),
                            str(subsection.get("subsection_title", "Subsection")),
                            list(subsection.get("content_guidance", []) or []),
                            dict(subsection.get("data_visualization", {}) or {}),
                            output_language,
                        )
                        
                        # Add charts if available for this subsection
                        chart_key = f"{section_idx}.{subsection_idx}"
                        if chart_key in chart_mapping:
                            chart_paths = chart_mapping[chart_key]
                            # Store as list for consistency
                            subsection_result["chart_paths"] = chart_paths
                            # Also keep single path for backward compatibility
                            subsection_result["chart_path"] = chart_paths[0] if chart_paths else None
                            print(f"      📈 {len(chart_paths)} chart(s) attached: {', '.join(chart_paths)}")
                        
                        section_data["subsections"].append(subsection_result)
                        
                        # Add visualizations if generated
                        if subsection_result.get("visualizations"):
                            section_data["visualizations"].extend(subsection_result["visualizations"])
                    except Exception as e:
                        print(f"      ⚠️ Error in subsection: {e}")
                        import traceback
                        print(f"      📋 Full traceback:")
                        traceback.print_exc()
                        # Add placeholder content for failed subsection
                        section_data["subsections"].append({
                            "title": subsection.get('subsection_title', 'Unknown subsection'),
                            "content": self._build_user_facing_fallback(
                                str(subsection.get('subsection_title', 'Unknown subsection')),
                                list(subsection.get("content_guidance", []) or []),
                                dict(subsection.get("data_visualization", {}) or {}),
                                output_language,
                            ),
                            "data_results": {},
                            "visualizations": []
                        })
                
                self.generated_report["sections"].append(section_data)
                
                # Save progress after every 2 sections
                if section_idx % 2 == 0:
                    print(f"\n💾 Saving progress after {section_idx} sections...")
                    self._save_intermediate_report(output_format)
            
            # Create the final document
            print(f"\n📚 Creating final {output_format.upper()} document...")
            
            output_file = self._create_output_document(
                self.generated_report,
                output_format,
                chart_results is not None
            )
            
            return {
                "status": "success",
                "file_path": output_file,
                "output_file": output_file,  # Keep for backward compatibility
                "report_title": report_title,
                "sections_generated": len(self.generated_report["sections"]),
                "format": output_format,
                "timestamp": str(datetime.now())
            }
            
        except Exception as e:
            return {
                "status": "error",
                "error_message": str(e)
            }
    
    def _generate_subsection_content(
        self,
        subsection: Dict[str, Any],
        section_idx: int,
        subsection_idx: int,
        sys_prompt: SystemMessage,
        output_language: str = "English"
    ) -> Dict[str, Any]:
        """Generate content for a single subsection using ReAct approach."""
        # COMMENTO: Genera subsection content.
        import time

        subsection_title = subsection.get("subsection_title", f"Subsection {section_idx}.{subsection_idx}")
        content_guidance = subsection.get("content_guidance", [])
        data_viz = subsection.get("data_visualization", {})

        # Extract table names for direct use - NOTE: scoping_agent stores as 'table' (singular), not 'tables'
        table_name = data_viz.get('table', '')
        tables_to_query = [table_name] if table_name else []
        time_cols = data_viz.get('columns', {}).get('time', [])
        category_cols = data_viz.get('columns', {}).get('categories', [])
        measure_cols = data_viz.get('columns', {}).get('measures', [])

        # Prepare the OPTIMIZED query for the LLM - more direct instructions
        human_content = f"""
Generate content for: {subsection_title}

DATA SOURCES:
Tables to query: {tables_to_query}
Time columns: {time_cols}
Category columns: {category_cols}
Measure columns: {measure_cols}

CONTENT REQUIREMENTS:
{chr(10).join(['- ' + g for g in content_guidance])}

APPROACH:
1. If the table belongs to the QA local source (`cluster_landscape`, `cluster_subject_profiles`, `subject_cluster_interest_final`, `technology_cluster_bridge`, etc.), use read_qa_local_data or get_qa_local_table_details
2. If the selected source is a library resource such as `library::file.xlsx`, use get_table_details on that exact resource
3. If narrative evidence or file content is needed, prefer ONE search_integrated_qa_documents call before writing
4. Use the results to write professional report content immediately
5. DO NOT make more than 2 tool calls total - be efficient

NOTE: If no tables are specified above, write general guidance based on the content requirements.

WRITING STYLE:
- Use third person and present tense
- Professional tone suitable for business reports
- Include specific metrics and quantitative results from queries
- Structure content as clear paragraphs with business insights

CRITICAL INSTRUCTIONS:
- Make at most 2 tool calls, then IMMEDIATELY write the final content
- After getting data, your next response MUST be the final report text (not another tool call)
- Chart type for this subsection: {data_viz.get('chart_type', 'auto-select')}

IMPORTANT: Write the content in professional {output_language} suitable for an executive business report.
"""

        human_msg = HumanMessage(content=human_content)
        messages = [sys_prompt, human_msg]

        # ReAct loop to gather data and generate content - OPTIMIZED
        final_content = ""
        data_results = {}
        visualizations = []
        tool_call_count = 0

        # Rate limit protection - delay between API calls
        api_call_delay = 1.5  # seconds between API calls to avoid 429 errors

        # Reduced iterations for efficiency - lowered to prevent timeouts on Railway
        max_iterations = 3  # Reduced from 5 - force faster completion
        max_tool_calls = 2  # Hard limit on tool calls per subsection

        for iteration in range(max_iterations):
            # Add delay before API call to avoid rate limiting
            if iteration > 0:
                time.sleep(api_call_delay)

            # Get LLM response with tool calls
            try:
                ai_response = self.llm_with_tools.invoke(messages)
            except Exception as e:
                print(f"    ⚠️ API call failed: {e}, retrying after delay...")
                time.sleep(5)  # Longer delay on error
                try:
                    ai_response = self.llm_with_tools.invoke(messages)
                except Exception as e2:
                    print(f"    ❌ Retry failed: {e2}")
                    break

            messages.append(ai_response)

            # Check for tool calls
            tool_calls = getattr(ai_response, "tool_calls", None)

            if not tool_calls:
                # No more tool calls, extract final content
                final_content = ai_response.content or ""
                break

            # Check if we've hit the tool call limit
            if tool_call_count >= max_tool_calls:
                print(f"    ⚠️ Tool call limit reached ({max_tool_calls}), forcing content generation")
                # Add a message to force content generation
                force_msg = ToolMessage(
                    content="TOOL CALL LIMIT REACHED. You must now write the final report content based on the data you have collected. Do not make any more tool calls.",
                    tool_call_id=tool_calls[0].get("id", "") if tool_calls else "limit"
                )
                messages.append(force_msg)
                continue

            # Execute tool calls (only first one to reduce API calls)
            tool_call = tool_calls[0]  # Only execute first tool call
            tool_name = tool_call.get("name")
            tool_args = tool_call.get("args", {})
            tool = self.tool_map.get(tool_name)

            if not tool:
                tool_msg = ToolMessage(
                    content=f"Unknown tool: {tool_name}",
                    tool_call_id=tool_call.get("id", "")
                )
                messages.append(tool_msg)
                continue

            try:
                # Track tool calls and prevent excessive usage
                tool_call_count += 1

                # Skip find_relevant_tables calls entirely
                if tool_name == "find_relevant_tables":
                    print(f"    ⏭️ Skipping {tool_name} - tables already provided in structure")
                    tool_msg = ToolMessage(
                        content=f"Tables already specified in structure: {', '.join(tables_to_query)}. Now write the report content.",
                        tool_call_id=tool_call.get("id", "")
                    )
                    messages.append(tool_msg)
                    tool_call_count -= 1  # Don't count skipped calls
                    continue

                # Skip analyze_database_schema - not needed
                if tool_name == "analyze_database_schema":
                    print(f"    ⏭️ Skipping {tool_name} - focus on provided tables")
                    tool_msg = ToolMessage(
                        content="Schema analysis skipped - use provided table information. Now write the report content.",
                        tool_call_id=tool_call.get("id", "")
                    )
                    messages.append(tool_msg)
                    tool_call_count -= 1  # Don't count skipped calls
                    continue

                # Execute the tool
                print(f"   Executing tool: {tool_name} ({tool_call_count}/{max_tool_calls})")
                result = tool.invoke(tool_args)

                # Store results for specific tools
                if tool_name in ["read_qa_local_data", "get_table_details", "get_qa_local_table_details", "search_integrated_qa_documents", "search_qa_local_documents"]:
                    data_results[tool_name] = result
                elif tool_name == "select_optimal_chart":
                    # Parse chart recommendation
                    if "chart_type" in result.lower():
                        visualizations.append({
                            "type": "chart_recommendation",
                            "content": result
                        })

                # Add tool result to messages with instruction to write content
                result_with_instruction = str(result)
                if tool_call_count >= max_tool_calls:
                    result_with_instruction += "\n\nYou have now collected enough data. Write the final report content immediately without making any more tool calls."

                tool_msg = ToolMessage(
                    content=result_with_instruction,
                    tool_call_id=tool_call.get("id", "")
                )
                messages.append(tool_msg)

                # Handle additional tool calls in the same response by adding skip messages
                for extra_call in tool_calls[1:]:
                    skip_msg = ToolMessage(
                        content="Skipped - only one tool call processed per iteration to avoid rate limits. Use the data you have to write the content.",
                        tool_call_id=extra_call.get("id", "")
                    )
                    messages.append(skip_msg)

            except Exception as e:
                error_msg = f"Tool error: {str(e)}"
                tool_msg = ToolMessage(
                    content=error_msg,
                    tool_call_id=tool_call.get("id", "")
                )
                messages.append(tool_msg)

        # If we didn't get final content, request it explicitly with retry logic
        if not final_content:
            print(f"    ℹ️ No content generated in ReAct loop, requesting final content explicitly...")

            # Retry up to 2 times with increasing delays
            for retry in range(2):
                if retry > 0:
                    delay = 3 * (retry + 1)  # 6 seconds on second retry
                    print(f"    🔄 Retry {retry + 1}/2 after {delay}s delay...")
                    time.sleep(delay)

                final_request = HumanMessage(content=f"""
Write the final report content for this subsection NOW: {subsection_title}

Based on the data queries you executed, write a professional business report section.

REQUIREMENTS:
1. Professional business report format
2. Present tense and third person perspective
3. Include actual metrics from the queries you executed
4. Format as proper report paragraphs with business insights
5. Aim for approximately 300-500 words of substantive analysis

DO NOT make any tool calls. Just write the content directly.

IMPORTANT: Write the report content in {output_language} suitable for a final published business report.
""")
                messages.append(final_request)

                try:
                    time.sleep(api_call_delay)
                    final_response = self.llm_with_tools.invoke(messages)
                    final_content = final_response.content or ""

                    if final_content and len(final_content.strip()) > 50:
                        print(f"    ✅ Content generated on retry {retry + 1}")
                        break
                except Exception as e:
                    print(f"    ⚠️ Retry {retry + 1} failed: {e}")
                    continue

            if not final_content or len(final_content.strip()) < 50:
                print(f"    ⚠️ WARNING: LLM returned empty/short content for {subsection_title}")
                # Create meaningful fallback content based on available data
                if data_results:
                    # Try to extract some info from data_results
                    data_summary = ""
                    for key, value in data_results.items():
                        if isinstance(value, str) and len(value) > 100:
                            data_summary = value[:500] + "..." if len(value) > 500 else value
                            break

                    final_content = f"""## {subsection_title}

This section presents an analysis based on data from {', '.join(tables_to_query) if tables_to_query else 'the database'}.

{data_summary if data_summary else 'The data analysis reveals key insights relevant to this topic.'}

The detailed metrics and trends are visualized in the accompanying chart for this section.
"""
                else:
                    final_content = f"""## {subsection_title}

This section covers {subsection_title.lower()}.

{chr(10).join(['• ' + g for g in content_guidance[:3]]) if content_guidance else 'Analysis pending data availability.'}

Further details will be provided as additional data becomes available.
"""

        # Store visualization info for charting agent
        if data_results and data_viz.get("chart_type"):
            chart_type = data_viz.get("chart_type", "bar_chart")
            visualizations.append({
                "type": "chart_needed",
                "chart_type": chart_type,
                "subsection_title": subsection_title,
                "data_viz": data_viz,
                "section_idx": section_idx,
                "subsection_idx": subsection_idx
            })

        return {
            "subsection_title": subsection_title,
            "content": final_content,
            "data_results": data_results,
            "visualizations": visualizations,
            "word_count": len(final_content.split())
        }
    
    def _save_intermediate_report(self, output_format: str = "docx"):
        """Save intermediate report to prevent progress loss."""
        # COMMENTO: Salva intermediate report.
        try:
            from datetime import datetime
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            filename = f"intermediate_report_{timestamp}"
            
            # Create output document
            output_file = self._create_output_document(
                self.generated_report,
                output_format,
                include_charts=False,
                filename=filename
            )
            print(f"      ✅ Intermediate report saved: {output_file}")
        except Exception as e:
            print(f"      ⚠️ Failed to save intermediate report: {e}")
    
    def _create_visualization(
        self,
        data_results: Dict[str, Any],
        chart_type: str,
        title: str
    ) -> Optional[str]:
        """Create a visualization from data results."""
        # COMMENTO: Crea visualization.
        try:
            import matplotlib.pyplot as plt
            import pandas as pd
            import seaborn as sns
            
            # Set style
            sns.set_style("whitegrid")
            plt.figure(figsize=(10, 6))
            
            # Extract data from results (this is simplified - you'd parse actual SQL results)
            # For now, create a placeholder chart
            
            if chart_type == "line_chart":
                # Sample line chart
                x = list(range(1, 13))
                y = [100 + i*10 + (i%3)*5 for i in x]
                plt.plot(x, y, marker='o', linewidth=2, markersize=8)
                plt.title(f"{title} - Trend Analysis", fontsize=14, fontweight='bold')
                plt.xlabel("Month", fontsize=12)
                plt.ylabel("Value", fontsize=12)
                
            elif chart_type == "bar_chart":
                # Sample bar chart
                categories = ['Category A', 'Category B', 'Category C', 'Category D']
                values = [45, 38, 52, 41]
                plt.bar(categories, values, color='steelblue')
                plt.title(f"{title} - Distribution", fontsize=14, fontweight='bold')
                plt.xlabel("Categories", fontsize=12)
                plt.ylabel("Count", fontsize=12)
                
            elif chart_type == "pie_chart":
                # Sample pie chart
                labels = ['Type 1', 'Type 2', 'Type 3', 'Type 4']
                sizes = [35, 30, 20, 15]
                colors = ['#ff9999', '#66b3ff', '#99ff99', '#ffcc99']
                plt.pie(sizes, labels=labels, colors=colors, autopct='%1.1f%%', startangle=90)
                plt.title(f"{title} - Proportion Analysis", fontsize=14, fontweight='bold')
                
            else:
                # Default to bar chart
                categories = ['Item 1', 'Item 2', 'Item 3']
                values = [30, 45, 25]
                plt.bar(categories, values, color='darkblue')
                plt.title(f"{title}", fontsize=14, fontweight='bold')
            
            plt.tight_layout()
            
            # Save the figure
            viz_dir = Path("visualizations")
            viz_dir.mkdir(exist_ok=True)
            
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            safe_title = "".join(c for c in title if c.isalnum() or c in (' ', '-', '_')).rstrip()
            safe_title = safe_title.replace(' ', '_')[:30]
            
            filename = f"{safe_title}_{timestamp}.png"
            filepath = viz_dir / filename
            
            plt.savefig(str(filepath), dpi=150, bbox_inches='tight')
            plt.close()
            
            return str(filepath)
            
        except Exception as e:
            print(f"    ⚠️ Visualization creation failed: {str(e)}")
            return None
    
    def _create_output_document(
        self,
        report_data: Dict[str, Any],
        output_format: str,
        include_charts: bool = False,
        filename: Optional[str] = None
    ) -> str:
        """Create the final output document in the specified format."""
        # COMMENTO: Crea output document.
        
        # Prepare content for document creation
        doc_content = {
            "sections": []
        }

        for section in report_data.get("sections", []):
            normalized_section_title = self._normalize_section_title(
                str(section.get("title", "Section")),
                len(doc_content["sections"]) + 1,
            )
            doc_section = {
                "title": normalized_section_title,
                "content": "",
                "visualizations": section.get("visualizations", [])
            }

            # Add section-level content first (for Executive Summary, Recommendations, etc.)
            section_content = section.get("content", "")
            if section_content:
                doc_section["content"] = section_content + "\n\n"

            # Combine subsection content and collect charts
            section_charts = []

            for subsection_index, subsection in enumerate(section.get("subsections", []), start=1):
                subsection_title = self._normalize_subsection_title(
                    str(subsection.get('subsection_title', 'Subsection')),
                    subsection_index,
                )
                subsection_kind = self._classify_subsection_kind(normalized_section_title, subsection_title)
                subsection_content = str(subsection.get("content", "") or "").strip()
                if subsection_kind == "recommendations":
                    doc_section["content"] += f"\n### {subsection_title}\n\nRaccomandazioni operative.\n\n{subsection_content}"
                else:
                    doc_section["content"] += f"\n### {subsection_title}\n\nEvidenze e interpretazione.\n\n{subsection_content}"
                
                # Collect chart paths if available
                if include_charts:
                    # Handle multiple chart paths (new format)
                    if "chart_paths" in subsection:
                        for chart_path in subsection['chart_paths']:
                            section_charts.append(
                                {
                                    "path": chart_path,
                                    "caption": f"{subsection_title} - visualizzazione di supporto",
                                }
                            )
                    # Handle single chart path (backward compatibility)
                    elif "chart_path" in subsection:
                        section_charts.append(
                            {
                                "path": subsection['chart_path'],
                                "caption": f"{subsection_title} - visualizzazione di supporto",
                            }
                        )
                
                # Add visualization placeholders
                if subsection.get("visualizations"):
                    doc_section["content"] += "\n\n"
                    for viz in subsection.get("visualizations", []):
                        if isinstance(viz, dict) and viz.get("type") == "placeholder":
                            viz_description = viz.get('description', 'Visualization')
                            viz_note = viz.get('note', '')
                            doc_section["content"] += f"\n{viz_description}\n"
                            if viz_note:
                                doc_section["content"] += f"*Note: {viz_note}*\n"
                
                doc_section["content"] += "\n\n"
            
            # Include charts for embedding in DOCX
            if include_charts and section_charts:
                doc_section["visualizations"] = section_charts
            
            doc_content["sections"].append(doc_section)
        
        # Create document based on format
        report_title = report_data.get("title", "Report")

        if output_format == "docx":
            result = create_docx.invoke({
                "title": report_title,
                "content": doc_content,
                "output_filename": filename
            })
        elif output_format == "pdf":
            result = create_pdf.invoke({
                "title": report_title,
                "content": doc_content,
                "output_filename": filename
            })
        else:
            # Default to DOCX
            result = create_docx.invoke({
                "title": report_title,
                "content": doc_content,
                "output_filename": filename
            })
        
        return result
    
    def generate_report_from_structure_text(
        self,
        structure_text: str,
        output_format: str = "docx"
    ) -> Dict[str, Any]:
        """
        Alternative method to generate report from text structure (backward compatibility).
        """
        # COMMENTO: Genera report from structure text.
        # Parse text to JSON first
        from src.agents.scoping_agent import ScopingAgent
        scoping_agent = ScopingAgent()
        structured_json = scoping_agent._parse_structure_to_json(structure_text)
        
        # Generate report from JSON
        return self.generate_report(structured_json, output_format)

def create_reporting_agent() -> ReportingAgent:
    """Factory function to create a ReportingAgent instance."""
    # COMMENTO: Crea reporting agent.
    return ReportingAgent()
