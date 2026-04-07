import sys
import os
from typing import Dict, Any, Optional, List
from datetime import datetime
import asyncio
import logging
import json
from pathlib import Path

# Add parent directory to path to import agents
sys.path.append(os.path.join(os.path.dirname(__file__), '../..'))

from src.agents.scoping_agent import ScopingAgent
from backend.models.schemas import AgentStatus, SessionState, Message, MessageRole

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)


class AgentOrchestrator:
    """Orchestrates the workflow between scoping, reporting, and charting agents."""

    def __init__(self):
        # Don't create scoping_agent here - create fresh instance per request
        # to avoid memory contamination between different reports
        # COMMENTO: Inizializza l'istanza.
        self.sessions: Dict[str, SessionState] = {}

        # Ensure debug output directory exists
        self.debug_dir = Path("debug_output")
        self.debug_dir.mkdir(exist_ok=True)

    def _detect_language(self, text: str) -> str:
        """
        Simple language detection based on common words.
        Returns 'Italian' or 'English'.
        """
        # COMMENTO: Gestisce detect language.
        text_lower = text.lower()

        # Common Italian words/patterns
        italian_indicators = [
            'il ', 'la ', 'lo ', 'le ', 'gli ', 'un ', 'una ',  # Articles
            'di ', 'da ', 'in ', 'con ', 'su ', 'per ',  # Prepositions
            'che ', 'sono ', 'è ', 'hanno ', 'dei ', 'delle ',  # Common verbs/expressions
            'questo', 'questa', 'questi', 'queste',  # Demonstratives
            'dammi', 'vorrei', 'generare', 'creare', 'analisi', 'report'
        ]

        # Count Italian indicators
        italian_count = sum(1 for indicator in italian_indicators if indicator in text_lower)

        # If we find 3 or more Italian indicators, assume Italian
        if italian_count >= 3:
            logger.info(f"Language detected: Italian (found {italian_count} indicators)")
            return "Italian"

        logger.info(f"Language detected: English (found {italian_count} Italian indicators)")
        return "English"

    def _is_italian_session(self, session: SessionState) -> bool:
        """Whether the current session should use Italian user-facing copy."""
        scoping_agent = session.metadata.get("scoping_agent")
        if scoping_agent and getattr(scoping_agent, "structure_metadata", None):
            return str(scoping_agent.structure_metadata.get("output_language", "English")).lower().startswith("ital")
        return str(session.metadata.get("output_language", "English")).lower().startswith("ital")

    def _validate_visualization_data(self, structured_json: Dict[str, Any]) -> List[Dict[str, Any]]:
        """
        Validate all visualization data in the structured JSON.
        Returns a list of validation issues found.
        """
        # COMMENTO: Verifica visualization data.
        issues = []
        sections = structured_json.get("sections", [])

        for section_idx, section in enumerate(sections, 1):
            section_title = section.get("section_title", f"Section {section_idx}")
            subsections = section.get("subsections", [])

            for subsection_idx, subsection in enumerate(subsections, 1):
                subsection_title = subsection.get("subsection_title", f"Subsection {subsection_idx}")
                location = f"Section {section_idx}.{subsection_idx}: {subsection_title}"

                # Check for visualization data
                visualization = subsection.get("visualization") or subsection.get("data_visualization")

                # Skip subsections without visualization data (valid for dynamic templates)
                if visualization is None:
                    continue

                # Also skip if visualization exists but is an empty dict
                if not visualization or not isinstance(visualization, dict):
                    continue

                # Validate chart type
                chart_type = visualization.get("chart_type", "")

                # Skip subsections with no chart_type (valid for dynamic templates - no chart needed)
                if not chart_type:
                    continue

                # Skip intentionally non-chartable types (Table is valid - will be rendered as data table in report)
                if chart_type.lower() in ["none", "n/a", "dashboard"]:
                    continue

                # Validate table
                table = visualization.get("table", "")
                tables = visualization.get("tables", [])

                if not table and not tables:
                    issues.append({
                        "location": location,
                        "severity": "error",
                        "issue": "Missing table",
                        "details": "No 'table' field found"
                    })
                elif isinstance(table, list):
                    issues.append({
                        "location": location,
                        "severity": "error",
                        "issue": "Table is a list",
                        "details": f"Table should be a string, got list: {table}"
                    })

                # Validate columns
                columns = visualization.get("columns", {})
                if not columns:
                    issues.append({
                        "location": location,
                        "severity": "error",
                        "issue": "Missing columns data",
                        "details": "No 'columns' field found"
                    })
                else:
                    time_cols = columns.get("time", [])
                    cat_cols = columns.get("categories", [])
                    measure_cols = columns.get("measures", [])

                    if not time_cols and not cat_cols and not measure_cols:
                        issues.append({
                            "location": location,
                            "severity": "error",
                            "issue": "All column types are empty",
                            "details": "At least one of time/categories/measures must have columns"
                        })

        return issues

    def _save_debug_files(self, structured_json: Dict[str, Any], issues: List[Dict[str, Any]],
                          timestamp: str, error_message: str = None):
        """Save debug files when errors occur."""
        # COMMENTO: Salva debug files.
        try:
            # Save JSON
            json_file = self.debug_dir / f"backend_structure_{timestamp}.json"
            with open(json_file, 'w', encoding='utf-8') as f:
                json.dump(structured_json, f, indent=2, ensure_ascii=False)

            logger.info(f"Debug JSON saved to: {json_file}")

            # Save validation issues if any
            if issues:
                issues_file = self.debug_dir / f"backend_validation_issues_{timestamp}.json"
                with open(issues_file, 'w', encoding='utf-8') as f:
                    json.dump(issues, f, indent=2, ensure_ascii=False)
                logger.info(f"Validation issues saved to: {issues_file}")

            # Save error log if provided
            if error_message:
                error_file = self.debug_dir / f"backend_error_{timestamp}.txt"
                with open(error_file, 'w', encoding='utf-8') as f:
                    f.write(f"Timestamp: {timestamp}\n")
                    f.write(f"Error: {error_message}\n\n")
                    f.write("Validation Issues:\n")
                    for issue in issues:
                        f.write(f"  - {issue['location']}: {issue['issue']}\n")
                        f.write(f"    {issue['details']}\n")
                logger.info(f"Error log saved to: {error_file}")

            return {
                "json_file": str(json_file),
                "issues_file": str(issues_file) if issues else None,
                "error_file": str(error_file) if error_message else None
            }
        except Exception as e:
            logger.error(f"Failed to save debug files: {str(e)}")
            return None

    def create_session(self, chat_id: str) -> SessionState:
        """Create a new session for a chat."""
        # COMMENTO: Crea session.
        session = SessionState(
            chat_id=chat_id,
            agent_status=AgentStatus.IDLE,
            scoping_phase=True,
            awaiting_confirmation=False,
            metadata={}
        )
        self.sessions[chat_id] = session
        return session

    def get_session(self, chat_id: str) -> Optional[SessionState]:
        """Get existing session or create new one."""
        # COMMENTO: Restituisce session.
        if chat_id not in self.sessions:
            return self.create_session(chat_id)
        return self.sessions[chat_id]

    def _is_report_request(self, message: str) -> bool:
        """Detect if user message is a report request."""
        # COMMENTO: Verifica se report request.
        report_keywords = [
            # English keywords
            "report", "analysis", "generate", "create report", "analyze",
            "dashboard", "visualization", "chart", "data", "summary",
            "metrics", "kpi", "performance", "trend", "insights",
            # Italian keywords
            "rapporto", "report", "analisi", "genera", "crea", "creare",
            "dashboard", "visualizzazione", "grafico", "dati", "riepilogo",
            "metriche", "prestazioni", "tendenze", "tendenza", "insight",
            "dammi", "voglio", "vorrei", "mostrami"
        ]
        message_lower = message.lower()
        return any(keyword in message_lower for keyword in report_keywords)

    async def _handle_normal_conversation(self, session: SessionState, user_message: str) -> Dict[str, Any]:
        """Handle normal conversational messages."""
        # COMMENTO: Gestisce handle normal conversation.
        # Simple conversational responses
        user_lower = user_message.lower().strip()

        if user_lower in ["hi", "hello", "hey", "greetings"]:
            return {
                "status": "success",
                "message": (
                    "Hello! I'm MARS (Multi-Agent Reporting System). I can help you create comprehensive "
                    "reports by analyzing your database and generating visualizations.\n\n"
                    "Describe the type of report you need and I'll guide you step by step!"
                ),
                "agent_status": "idle"
            }
        elif user_lower in [
            "help", "what can you do", "how does this work"
        ]:
            return {
                "status": "success",
                "message": """I'm MARS, your AI assistant for reporting. Here's how I can help:

**Create custom reports**
- Generate detailed business reports with data analysis
- Produce visualizations (charts, tables, dashboards)
- Analyze database tables and schemas

**Interactive workflow**
1. Tell me what report you need
2. I create an initial structure
3. You can refine it (add tables, modify sections, etc.)
4. I generate the final report with data and charts

**Example requests**
- "Create a sales performance report for Q4 2024"
- "Analyze customer satisfaction trends"
- "Generate an incident management report"

Tell me what you need and let's get started!""",
                "agent_status": "idle"
            }
        else:
            return {
                "status": "success",
                "message": "I'm here to help you create reports and analyze data. Can you describe what type of report or analysis you'd like?",
                "agent_status": "idle"
            }

    async def process_message(
        self,
        chat_id: str,
        user_message: str,
        use_default_prompt: bool = True
    ) -> Dict[str, Any]:
        """Process user message and route to appropriate agent."""
        # COMMENTO: Gestisce process message.
        session = self.get_session(chat_id)

        # Store use_default_prompt in session metadata for use throughout the workflow
        session.metadata["use_default_prompt"] = use_default_prompt

        try:
            has_scoping_agent = session.metadata.get("scoping_agent") is not None

            # Phase 0: Structure confirmation has priority once the structure is frozen
            if session.awaiting_confirmation:
                return await self._handle_structure_confirmation(session, user_message)

            # Phase 1: Active scoping wizard keeps ownership of the conversation
            if session.scoping_phase and has_scoping_agent:
                return await self._handle_scoping_refinement(session, user_message)

            # Phase 0: Normal conversation (when idle and not a report request)
            if session.agent_status == AgentStatus.IDLE and not self._is_report_request(user_message):
                return await self._handle_normal_conversation(session, user_message)

            # Phase 2: Initial scoping with Scoping Agent (report request detected)
            if session.scoping_phase and session.agent_status == AgentStatus.IDLE and self._is_report_request(user_message):
                return await self._handle_initial_scoping(session, user_message)

            # Phase 3: Report generation (after confirmation)
            elif session.agent_status == AgentStatus.STRUCTURING:
                return await self._handle_report_generation(session, user_message)

            else:
                return await self._handle_normal_conversation(session, user_message)

        except Exception as e:
            session.agent_status = AgentStatus.ERROR
            return {
                "status": "error",
                "message": f"Error processing message: {str(e)}"
            }

    async def _handle_initial_scoping(self, session: SessionState, user_message: str) -> Dict[str, Any]:
        """Handle initial report brief and generate first structure."""
        # COMMENTO: Gestisce handle initial scoping.
        session.agent_status = AgentStatus.SCOPING

        # Create fresh scoping agent to avoid memory contamination
        logger.info("Creating fresh ScopingAgent instance for new report")
        scoping_agent = ScopingAgent()

        # Detect language from user message
        output_language = self._detect_language(user_message)
        logger.info(f"Output language set to: {output_language}")

        # Get use_default_prompt from session metadata
        use_default_prompt = session.metadata.get("use_default_prompt", True)
        logger.info(f"Using default prompt template: {use_default_prompt}")

        # Generate initial structure
        result = scoping_agent.run_scoping_session(
            initial_brief=user_message,
            years=None,
            output_language=output_language,
            use_default_prompt=use_default_prompt
        )

        # Store the scoping agent in session for this conversation
        session.metadata["scoping_agent"] = scoping_agent

        if result.get("status") == "scoping_ready":
            session.current_structure = result["initial_structure"]
            session.metadata["initial_brief"] = user_message
            session.metadata["output_language"] = output_language

            # Format response for user
            if output_language.lower().startswith("ital"):
                response_content = f"""## Struttura Iniziale Del Report

Ho analizzato la tua richiesta e ho preparato una prima struttura del report.

---

{result['initial_structure']}

---

## Prossimi Passi

{result['scoping_options']}"""
            else:
                response_content = f"""## Initial Report Structure

I've analyzed your request and created an initial structure for the report.

---

{result['initial_structure']}

---

## Next Steps

{result['scoping_options']}"""

            return {
                "status": "success",
                "message": response_content,
                "agent_status": "scoping",
                "structure": result["initial_structure"]
            }
        else:
            return {
                "status": "error",
                "message": result.get("error_message", "Impossibile generare la struttura iniziale." if output_language.lower().startswith("ital") else "Unable to generate initial structure")
            }

    async def _handle_scoping_refinement(self, session: SessionState, user_message: str) -> Dict[str, Any]:
        """Handle user's scoping choices (1-4)."""
        # COMMENTO: Gestisce handle scoping refinement.
        is_italian = self._is_italian_session(session)

        # Get the scoping agent from session
        scoping_agent = session.metadata.get("scoping_agent")
        if not scoping_agent:
            logger.error("No scoping agent found in session")
            return {"status": "error", "message": "Sessione scaduta. Avvia un nuovo report." if is_italian else "Session expired. Please start a new report."}

        result = scoping_agent.process_scoping_input(user_message)

        if result.get("status") == "success" and result.get("final_report_structure"):
            session.current_structure = result["final_report_structure"]
            session.scoping_phase = False
            session.awaiting_confirmation = True
            session.agent_status = AgentStatus.STRUCTURING

            if is_italian:
                response_content = f"""## Struttura Finale

Questa e la struttura finale del report, pronta per l'ultima conferma prima della generazione.

---

{result['final_report_structure']}

---

## Vuoi generare il report?

Se confermi ora, iniziero a generare il report completo sulla base di questa struttura.
Se invece vuoi ancora modificare la scaletta, tornerai al menu di definizione.

**Rispondi "si"** per avviare la generazione del report
**Rispondi "no"** per tornare alle modifiche"""
            else:
                response_content = f"""## Final Structure

Here is the final structure of your report, ready for one last confirmation before generation.

---

{result['final_report_structure']}

---

## Generate the report?

If you confirm now, I will generate the complete report based on this structure.
If you still want to adjust the outline, you will return to the scoping menu.

**Reply "yes"** to start report generation
**Reply "no"** to request further modifications"""

            return {
                "status": "success",
                "message": response_content,
                "agent_status": "awaiting_confirmation",
                "final_structure": result["final_report_structure"]
            }

        if result.get("status") == "structure_updated":
            session.current_structure = result["updated_structure"]
            session.agent_status = AgentStatus.SCOPING

            if is_italian:
                response_content = f"""## Struttura Aggiornata

Ho applicato le modifiche alla struttura del report.

---

{result['updated_structure']}

---

## Prossimi Passi

{result['scoping_options']}"""
            else:
                response_content = f"""## Updated Structure

I've applied the modifications to the report structure.

---

{result['updated_structure']}

---

## Next Steps

{result['scoping_options']}"""

            return {
                "status": "success",
                "message": response_content,
                "agent_status": "scoping",
                "updated_structure": result["updated_structure"]
            }

        session.agent_status = AgentStatus.SCOPING
        return {
            "status": "success",
            "message": result.get("message", "Elaborazione in corso..." if is_italian else "Processing..."),
            "agent_status": "scoping"
        }

    async def _handle_structure_confirmation(self, session: SessionState, user_message: str) -> Dict[str, Any]:
        """Handle user confirmation to proceed with report generation."""
        # COMMENTO: Gestisce handle structure confirmation.
        user_input = user_message.strip().lower()
        is_italian = self._is_italian_session(session)

        if user_input in ["yes", "y", "proceed", "confirm", "si", "s"]:
            session.awaiting_confirmation = False
            session.agent_status = AgentStatus.REPORTING

            # Get the scoping agent from session
            scoping_agent = session.metadata.get("scoping_agent")
            if not scoping_agent:
                logger.error("No scoping agent found in session")
                return {"status": "error", "message": "Sessione scaduta. Avvia un nuovo report." if is_italian else "Session expired. Please start a new report."}

            # Get the finalized structure
            print("\n" + "="*100)
            print("USER CONFIRMED WITH 'YES' - STARTING REPORT GENERATION PROCESS")
            print("="*100 + "\n")
            logger.info("User confirmed - retrieving finalized structure from scoping agent")

            final_structure = scoping_agent.finalize_structure()
            print(f"Finalize structure returned status: {final_structure.get('status')}")
            print(f"Has structured_json: {'structured_json' in final_structure}")

            if final_structure.get("status") == "success":
                session.metadata["final_structure"] = final_structure
                print("✓ Final structure stored in session metadata")
                print("✓ About to call _handle_report_generation...\n")

                # Immediately start generating the report
                logger.info("User confirmed - starting report generation immediately")
                return await self._handle_report_generation(session, user_message)
            else:
                return {
                "status": "error",
                "message": "Impossibile confermare la struttura. Riprova." if is_italian else "Unable to finalize structure. Please try again."
            }

        elif user_input in ["no", "n", "cancel", "annulla"]:
            session.awaiting_confirmation = False
            session.scoping_phase = True
            session.agent_status = AgentStatus.SCOPING

            # Get the scoping agent from session
            scoping_agent = session.metadata.get("scoping_agent")
            if not scoping_agent:
                logger.error("No scoping agent found in session")
                return {"status": "error", "message": "Sessione scaduta. Avvia un nuovo report." if is_italian else "Session expired. Please start a new report."}

            scoping_options = scoping_agent.present_scoping_options()
            session.metadata.pop("last_choice", None)

            return {
                "status": "success",
                "message": (
                    f"""Va bene, continuiamo a rifinire la struttura.

{scoping_options}"""
                    if is_italian else
                    f"""No problem! Let's continue refining the structure.

{scoping_options}"""
                ),
                "agent_status": "scoping"
            }

        else:
            return {
                "status": "success",
                "message": 'Rispondi "si" per procedere o "no" per richiedere altre modifiche.' if is_italian else 'Reply "yes" to proceed or "no" to request more modifications.',
                "agent_status": "awaiting_confirmation"
            }

    async def _handle_report_generation(
        self,
        session: SessionState,
        user_message: str,
        progress_callback=None
    ) -> Dict[str, Any]:
        """Handle report generation with Reporting and Charting agents.

        Args:
            session: The current session state
            user_message: The user's message
            progress_callback: Optional async callback for progress updates (progress%, message)
        """
        # COMMENTO: Gestisce handle report generation.
        session.agent_status = AgentStatus.REPORTING

        async def report_progress(progress: int, message: str):
            """Helper to report progress if callback is provided."""
            # COMMENTO: Gestisce report progress.
            if progress_callback:
                try:
                    await progress_callback(progress, message)
                except Exception as e:
                    logger.warning(f"Progress callback failed: {e}")

        try:
            # Generate timestamp at the beginning for use in debug files and output
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")

            print("\n" + "🔥" * 50)
            print("🔥 ENTERING _handle_report_generation METHOD")
            print("🔥" * 50)
            logger.info("=" * 80)
            logger.info("STARTING REPORT GENERATION")
            logger.info("=" * 80)

            await report_progress(10, "Initializing report generation...")

            # Initialize reporting agent
            print("Step 1: Importing reporting agent...")
            logger.info("Importing reporting agent...")
            from src.agents.reporting_agent import ReportingAgent

            print("Step 2: Creating ReportingAgent instance...")
            logger.info("Creating ReportingAgent instance...")
            reporting_agent = ReportingAgent()
            print("✓ ReportingAgent instance created")

            # Get the finalized structure from session
            print("Step 3: Retrieving final structure from session metadata...")
            final_structure = session.metadata.get("final_structure")

            if not final_structure:
                print("❌ ERROR: No finalized structure found in session metadata")
                logger.error("No finalized structure found in session metadata")
                return {
                    "status": "error",
                    "message": "Final structure not found. Please restart the scoping process."
                }

            print("✓ Retrieved final structure from session")
            logger.info("Retrieved final structure from session")

            # Generate the report
            print("Step 4: Extracting structured_json from final_structure...")
            structured_json = final_structure.get("structured_json")
            if not structured_json:
                print("❌ ERROR: No structured_json in final_structure")
                raise Exception("No structured_json found in final_structure")

            # Add metadata to structured_json so reporting agent can access language info
            if "metadata" not in structured_json:
                structured_json["metadata"] = final_structure.get("metadata", {})
                print(f"✓ Added metadata to structured_json (language: {structured_json['metadata'].get('output_language', 'English')})")

            print(f"✓ Structured JSON has {len(structured_json.get('sections', []))} sections")
            logger.info(f"Structured JSON has {len(structured_json.get('sections', []))} sections")

            # DEBUG: Print the entire structured JSON
            print("\n" + "="*80)
            print("DEBUG: STRUCTURED JSON FROM SCOPING AGENT")
            print("="*80)
            print(json.dumps(structured_json, indent=2))
            print("="*80 + "\n")

            # VALIDATION: Validate visualization data before proceeding
            print("Step 4.5: Validating visualization data...")
            logger.info("Validating visualization data...")
            validation_issues = self._validate_visualization_data(structured_json)

            # Count errors
            errors = [i for i in validation_issues if i["severity"] == "error"]
            warnings = [i for i in validation_issues if i["severity"] == "warning"]

            if errors:
                logger.error(f"Found {len(errors)} validation error(s) in visualization data")
                for error in errors:
                    logger.error(f"  - {error['location']}: {error['issue']}")

                # Save debug files
                self._save_debug_files(
                    structured_json,
                    validation_issues,
                    timestamp,
                    f"Validation failed with {len(errors)} error(s)"
                )

                return {
                    "status": "error",
                    "message": f"""## Validation Error

Found {len(errors)} error(s) in the report structure that prevent chart generation.

**Errors:**
""" + "\n".join([f"- {e['location']}: {e['issue']}" for e in errors[:5]]) + f"""

Debug files have been saved in `debug_output/` for analysis.
Contact technical support if the problem persists."""
                }

            if warnings:
                logger.warning(f"Found {len(warnings)} validation warning(s)")
                for warning in warnings:
                    logger.warning(f"  - {warning['location']}: {warning['issue']}")

            logger.info(f"✓ Validation passed: {len(errors)} errors, {len(warnings)} warnings")
            print(f"✓ Validation passed: {len(errors)} errors, {len(warnings)} warnings")

            await report_progress(20, "Validation passed, preparing output...")

            # Create output directory if it doesn't exist
            print("Step 5: Creating output directory...")
            output_dir = os.path.join(os.getcwd(), "output")
            os.makedirs(output_dir, exist_ok=True)
            print(f"✓ Output directory: {output_dir}")
            logger.info(f"Output directory: {output_dir}")

            # Generate unique filename using timestamp created at method start
            output_filename = f"report_{timestamp}.docx"
            output_path = os.path.join(output_dir, output_filename)
            print(f"✓ Target output file: {output_path}")
            logger.info(f"Target output file: {output_path}")

            # STEP 6: Generate charts first using ChartingAgent (OPTIONAL)
            print("\n" + "📊" * 50)
            print("📊 STEP 6: GENERATING CHARTS WITH CHARTING AGENT")
            print("📊" * 50 + "\n")
            logger.info("=" * 80)
            logger.info("CALLING CHARTING AGENT TO GENERATE CHARTS")
            logger.info("=" * 80)

            await report_progress(30, "Generating charts...")

            chart_results = None
            try:
                from src.agents.charting_agent import ChartingAgent
                charting_agent = ChartingAgent()

                print("Creating charts for visualizations...")
                chart_results = charting_agent.generate_charts_for_report(structured_json)
                print(f"✓ Chart generation completed: {chart_results.get('total_charts_generated', 0)} charts created")
                logger.info(f"Chart generation completed: {chart_results.get('total_charts_generated', 0)} charts")

                # Check if any charts failed
                failed_charts = chart_results.get('failed_charts', 0)
                if failed_charts > 0:
                    logger.warning(f"{failed_charts} chart(s) failed to generate")
                    print(f"⚠️  {failed_charts} chart(s) failed to generate")

                    # Save debug files for failed charts
                    self._save_debug_files(
                        structured_json,
                        validation_issues,
                        timestamp,
                        f"{failed_charts} chart(s) failed during generation"
                    )

            except Exception as chart_error:
                print(f"\n⚠ Warning: Chart generation failed: {str(chart_error)}")
                print("Continuing with report generation without charts...\n")
                logger.warning(f"Chart generation failed (continuing without charts): {str(chart_error)}")
                import traceback
                error_traceback = traceback.format_exc()
                print(error_traceback)

                # Save debug files on chart generation error
                self._save_debug_files(
                    structured_json,
                    validation_issues,
                    timestamp,
                    f"Chart generation exception: {str(chart_error)}\n\n{error_traceback}"
                )

                chart_results = None

            # STEP 7: Generate the report using the reporting agent
            print("\n" + "🚀" * 50)
            print("🚀 STEP 7: CALLING REPORTING AGENT TO GENERATE ACTUAL REPORT")
            print("🚀 This is where the real report generation happens!")
            print("🚀" * 50 + "\n")
            logger.info("=" * 80)
            logger.info("CALLING REPORTING AGENT TO GENERATE REPORT")
            logger.info("=" * 80)

            await report_progress(50, "Generating report content (this may take a few minutes)...")

            report_result = reporting_agent.generate_report(
                structured_json=structured_json,
                output_format="docx",
                chart_results=chart_results
            )

            print(f"\n✓ Report generation call completed!")
            print(f"✓ Report result status: {report_result.get('status')}")
            logger.info(f"Report result status: {report_result.get('status')}")

            await report_progress(90, "Finalizing report...")

            # Check if generation was successful
            if report_result.get("status") != "success":
                error_msg = report_result.get("message", "Errore sconosciuto durante la generazione del report")
                logger.error(f"Report generation failed: {error_msg}")
                print(f"❌ Report generation failed: {error_msg}")
                raise Exception(error_msg)

            # Get the generated file path from report_result
            print("\nStep 8: Checking for generated file...")
            generated_path = report_result.get("file_path")
            print(f"Generated path from report_result: {generated_path}")

            if generated_path and os.path.exists(generated_path):
                # Copy to our output directory with our naming convention; fallback to agent path on failure
                import shutil
                try:
                    print(f"Copying from {generated_path} to {output_path}")
                    shutil.copy2(generated_path, output_path)
                    print(f"✓ File copied successfully")
                    logger.info(f"Copied report from {generated_path} to {output_path}")
                except Exception as copy_error:
                    print(f"⚠️  Could not copy to {output_path}: {copy_error}")
                    logger.warning(f"Could not copy to {output_path}: {copy_error}")
                    output_path = generated_path
                    output_filename = os.path.basename(output_path)
                    print(f"Using report path from agent: {output_path}")
                    logger.info(f"Using report path from agent: {output_path}")
            elif report_result.get("file_path"):
                # Use the path from report_result directly
                output_path = report_result.get("file_path")
                output_filename = os.path.basename(output_path)
                print(f"Using report path from agent: {output_path}")
                logger.info(f"Using report path from agent: {output_path}")
            else:
                print("⚠ WARNING: No file_path in report_result!")
                print(f"Report result keys: {list(report_result.keys())}")

            # Verify file exists
            if os.path.exists(output_path):
                file_size = os.path.getsize(output_path)
                print(f"✓ REPORT FILE EXISTS: {output_path}")
                print(f"✓ File size: {file_size} bytes")
                logger.info(f"Report file verified: {output_path} ({file_size} bytes)")
            else:
                print(f"❌ ERROR: Report file NOT FOUND at {output_path}")
                logger.error(f"Report file not found at {output_path}")

            logger.info("=" * 80)
            logger.info("REPORT GENERATION COMPLETED SUCCESSFULLY")
            logger.info(f"Report saved to: {output_path}")
            logger.info("=" * 80)

            session.agent_status = AgentStatus.COMPLETED
            session.metadata["report_path"] = output_path
            session.metadata["report_filename"] = output_filename

            response_data = {
                "status": "success",
                "message": f"""## Report Generation Completed

Your report has been successfully generated with:

- All sections and subsections populated with detailed content
- Visualizations based on your database data
- Charts and tables embedded in the document
- Final document in DOCX format ready to use

**The report is ready for download**

File name: `{output_filename}`""",
                "agent_status": "completed",
                "report_path": output_path,
                "report_filename": output_filename
            }

            logger.info(f"🎉 Returning response with report_filename: {output_filename}")
            logger.info(f"📦 Full response keys: {list(response_data.keys())}")

            return response_data

        except Exception as e:
            logger.error("=" * 80)
            logger.error("ERROR DURING REPORT GENERATION")
            logger.error(f"Error type: {type(e).__name__}")
            logger.error(f"Error message: {str(e)}")
            logger.error("=" * 80)
            import traceback
            error_traceback = traceback.format_exc()
            logger.error(error_traceback)

            # Save debug files on error
            try:
                final_structure = session.metadata.get("final_structure", {})
                structured_json_for_debug = final_structure.get("structured_json", {})

                if structured_json_for_debug:
                    timestamp_for_debug = datetime.now().strftime("%Y%m%d_%H%M%S")
                    self._save_debug_files(
                        structured_json_for_debug,
                        [],  # No validation issues in this context
                        timestamp_for_debug,
                        f"Report generation exception: {str(e)}\n\n{error_traceback}"
                    )
                    logger.info("Debug files saved for troubleshooting")
            except Exception as debug_error:
                logger.error(f"Failed to save debug files: {str(debug_error)}")

            session.agent_status = AgentStatus.ERROR
            return {
                "status": "error",
                "message": f"""## Report Generation Failed

**Error:** {str(e)}

Please verify:
- The database connection is configured correctly in the `.env` file
- All necessary tables are present in the database
- The reporting agent is initialized correctly

Debug files have been saved in `debug_output/` for analysis.
Consult the backend logs for more details."""
            }

    def reset_session(self, chat_id: str):
        """Reset a session to start fresh."""
        # COMMENTO: Reimposta session.
        if chat_id in self.sessions:
            del self.sessions[chat_id]


# Global orchestrator instance
orchestrator = AgentOrchestrator()
