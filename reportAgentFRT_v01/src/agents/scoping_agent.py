from __future__ import annotations
from typing import Dict, Any, List, Optional, Tuple
import json
import os
from datetime import datetime
from dotenv import load_dotenv
from enum import Enum

from langchain_openai import AzureChatOpenAI
from langchain_core.messages import SystemMessage, HumanMessage, AIMessage
from langchain_community.chat_message_histories import ChatMessageHistory
from langchain_core.prompts import PromptTemplate

from src.tools.tools import (
    find_relevant_qa_local_tables,
    get_attributes_by_table,
    analyze_qa_local_schema,
    get_qa_local_table_details,
    get_table_details,
    read_qa_local_data,
)

from src.agents.structure_agent import StructureAgent

load_dotenv()

class ScopingOption(Enum):
    ADD_DATABASE_TABLE = "1"
    MODIFY_SECTION = "2" 
    STRUCTURAL_CHANGES = "3"
    FINALIZE = "4"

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

class ScopingAgent:
    """Agent that manages iterative refinement of report structures with memory."""
    
    def __init__(self):
        # COMMENTO: Inizializza l'istanza.
        self.llm = _init_llm()
        self.structure_agent = StructureAgent()
        self.tools = [
            find_relevant_qa_local_tables,
            get_attributes_by_table,
            analyze_qa_local_schema,
            get_qa_local_table_details,
            get_table_details,
            read_qa_local_data,
        ]
        self.tool_map = {t.name: t for t in self.tools}
        
        # Memory for storing generated structures and conversation history
        self.memory = ChatMessageHistory()
        
        # Current report structure storage
        self.current_structure: Optional[str] = None
        self.structure_metadata: Dict[str, Any] = {}

        # Store schema info for table number mapping
        self.current_schema_info: List[Dict[str, Any]] = []
        self.wizard_state: Dict[str, Any] = {
            "active": False,
            "choice": None,
            "step": None,
            "data": {}
        }

    def _get_output_language(self) -> str:
        """Return the configured output language for the current session."""
        return self.structure_metadata.get("output_language", "English")

    def _is_italian(self) -> bool:
        """Whether the current session language is Italian."""
        return str(self._get_output_language()).lower().startswith("ital")

    def _menu_prompt(self) -> str:
        """Return the localized menu input prompt."""
        return "Inserisci la tua scelta" if self._is_italian() else "Enter your choice"

    def _back_hint(self) -> str:
        """Return a localized hint for returning to the main menu."""
        if self._is_italian():
            return "Puoi scrivere `indietro`, `menu` o `annulla` per tornare al menu principale senza applicare modifiche."
        return "You can type `back`, `menu`, or `cancel` to return to the main menu without applying changes."

    def _confirm_hint(self) -> str:
        """Return a localized confirmation hint."""
        if self._is_italian():
            return "Quando sei soddisfatto, scrivi `conferma` per applicare la modifica."
        return "When you are ready, type `confirm` to apply the change."

    def _reset_wizard_state(self):
        """Reset the transient wizard state."""
        self.wizard_state = {
            "active": False,
            "choice": None,
            "step": None,
            "data": {}
        }

    def _start_wizard(self, choice: str, step: str, data: Optional[Dict[str, Any]] = None):
        """Initialize the wizard state for one scoping option."""
        self.wizard_state = {
            "active": True,
            "choice": choice,
            "step": step,
            "data": dict(data or {})
        }

    def _normalized_input(self, text: str) -> str:
        """Normalize free-form user input for command matching."""
        return str(text or "").strip().lower()

    def _is_menu_command(self, text: str) -> bool:
        """Whether the input should bring the user back to the main scoping menu."""
        normalized = self._normalized_input(text)
        return normalized in {"menu", "torna al menu", "back to menu", "cancel", "annulla"}

    def _is_back_command(self, text: str) -> bool:
        """Whether the input should move one step back inside the current wizard."""
        normalized = self._normalized_input(text)
        return normalized in {"back", "indietro"}

    def _is_confirm_command(self, text: str) -> bool:
        """Whether the input confirms the current wizard action."""
        normalized = self._normalized_input(text)
        return normalized in {"confirm", "conferma"}
        
    def store_structure_in_memory(self, structure: str, metadata: Dict[str, Any]):
        """Store the generated structure in memory for future reference."""
        # COMMENTO: Gestisce store structure in memory.
        self.current_structure = structure
        self.structure_metadata = metadata

        # Add to conversation memory
        self.memory.add_ai_message(
            f"Generated report structure stored in memory:\n{structure}"
        )
        
    def get_available_tables_schema(self) -> List[Dict[str, Any]]:
        """Get available database tables and their schemas for user selection."""
        # COMMENTO: Restituisce available tables schema.
        try:
            schema_sources = [analyze_qa_local_schema.invoke({})]

            tables = []
            for schema_info_str in schema_sources:
                lines = schema_info_str.split('\n')
                in_table_section = False
                for line in lines:
                    line = line.strip()

                    if not line or '===' in line or 'Database Schema Analysis' in line:
                        continue

                    if 'Total tables found:' in line:
                        in_table_section = True
                        continue

                    if line.startswith('Schema') and 'Table' in line and 'Columns' in line:
                        continue

                    if not in_table_section:
                        continue

                    parts = line.split()
                    if len(parts) >= 4:
                        schema = parts[0]
                        table_name = parts[1]
                        columns = parts[2]
                        rows = parts[3]
                        tables.append({
                            "table_name": table_name,
                            "description": f"schema {schema}, {columns} columns, {rows} rows"
                        })

            merged = []
            seen = set()
            for item in tables:
                key = item.get("table_name")
                if key in seen:
                    continue
                seen.add(key)
                merged.append(item)

            return merged if merged else [{"table_name": "No tables", "description": "\n\n".join(schema_sources)}]
        except Exception as e:
            return [{"error": f"Unable to retrieve schema: {str(e)}"}]
    
    def present_scoping_options(self) -> str:
        """Present the 4 scoping options to the user."""
        # COMMENTO: Gestisce present scoping options.
        if self._is_italian():
            options_text = f"""
La struttura iniziale del report e stata generata e salvata in memoria.

Scegli come vuoi procedere:

1. **Aggiungi tabelle dal database** - Inserisce nel report nuove tabelle e i relativi dati.
2. **Modifica sezione/sottosezione** - Cambia una parte specifica della struttura, ad esempio aggiungendo, rinominando o rimuovendo sezioni e sottosezioni.
3. **Cambia la struttura complessiva** - Applica modifiche piu ampie, come riordinare i capitoli, cambiare l'impostazione del report o aggiungere nuove aree di analisi.
4. **Conferma la struttura** - Chiude questa fase di definizione e ti mostra la versione finale della struttura prima di generare il report completo.

{self._back_hint()}

{self._menu_prompt()} (1-4):
"""
        else:
            options_text = f"""
The initial report structure has been generated and saved in memory.

Choose how you want to proceed:

1. **Add database tables** - Integrate new tables and their data into the report.
2. **Modify a section/subsection** - Change a specific part of the outline, for example by adding, renaming, or removing sections and subsections.
3. **Change the overall structure** - Apply broader structural changes such as reordering chapters, changing the report layout, or adding new analysis areas.
4. **Finalize the structure** - Close the scoping phase and review the final structure before generating the full report.

{self._back_hint()}

{self._menu_prompt()} (1-4):
"""
        return options_text

    def _build_section_action_options(self) -> str:
        """Return the available local section actions."""
        if self._is_italian():
            return (
                "Azioni disponibili:\n"
                "1. **Rinominare** la sezione o sottosezione selezionata\n"
                "2. **Aggiungere una sottosezione** collegata a quella parte del report\n"
                "3. **Rimuovere una sottosezione** esistente\n"
                "4. **Spostare la sezione** in un'altra posizione della scaletta\n\n"
                "Puoi rispondere con `1-4` oppure con il nome dell'azione."
            )
        return (
            "Available actions:\n"
            "1. **Rename** the selected section or subsection\n"
            "2. **Add a subsection** under that part of the report\n"
            "3. **Remove a subsection** that is no longer needed\n"
            "4. **Move the section** to another position in the outline\n\n"
            "You can reply with `1-4` or with the action name."
        )

    def _map_section_action(self, action_input: str) -> Optional[str]:
        """Map a user input to one of the supported local section actions."""
        normalized = self._normalized_input(action_input)
        aliases = {
            "rename": {"1", "rename", "rinomina", "rinominare"},
            "add_subsection": {"2", "add subsection", "aggiungi sottosezione", "aggiungere sottosezione", "add"},
            "remove_subsection": {"3", "remove subsection", "rimuovi sottosezione", "rimuovere sottosezione", "remove"},
            "move_section": {"4", "move", "move section", "sposta", "spostare", "sposta sezione"},
        }
        for action_key, values in aliases.items():
            if normalized in values:
                return action_key
        return None

    def _section_action_label(self, action_key: str) -> str:
        """Return the localized label for one section action."""
        labels = {
            "rename": "Rinominare" if self._is_italian() else "Rename",
            "add_subsection": "Aggiungere una sottosezione" if self._is_italian() else "Add a subsection",
            "remove_subsection": "Rimuovere una sottosezione" if self._is_italian() else "Remove a subsection",
            "move_section": "Spostare la sezione" if self._is_italian() else "Move the section",
        }
        return labels.get(action_key, action_key)

    def _build_section_details_prompt(self, section_name: str, action_key: str) -> str:
        """Return the detail prompt for the chosen local modification action."""
        action_label = self._section_action_label(action_key)
        if self._is_italian():
            prompts = {
                "rename": (
                    f"Stai modificando `{section_name}`.\n"
                    f"Azione scelta: **{action_label}**.\n\n"
                    "Indica il nuovo nome esatto della sezione o sottosezione.\n"
                    "Esempio: `Panorama competitivo e trend 2025`.\n\n"
                    "Puoi scrivere `indietro` per cambiare azione oppure `torna al menu` per uscire da questa modifica."
                ),
                "add_subsection": (
                    f"Stai modificando `{section_name}`.\n"
                    f"Azione scelta: **{action_label}**.\n\n"
                    "Descrivi la sottosezione da aggiungere e, se utile, il contenuto atteso.\n"
                    "Esempio: `Aggiungi una sottosezione su incentivi regionali con focus su bandi e strumenti fiscali`.\n\n"
                    "Puoi scrivere `indietro` per cambiare azione oppure `torna al menu` per uscire da questa modifica."
                ),
                "remove_subsection": (
                    f"Stai modificando `{section_name}`.\n"
                    f"Azione scelta: **{action_label}**.\n\n"
                    "Indica quale sottosezione vuoi rimuovere e, se serve, il motivo.\n"
                    "Esempio: `Rimuovi la sottosezione sui rischi normativi perche fuori ambito`.\n\n"
                    "Puoi scrivere `indietro` per cambiare azione oppure `torna al menu` per uscire da questa modifica."
                ),
                "move_section": (
                    f"Stai modificando `{section_name}`.\n"
                    f"Azione scelta: **{action_label}**.\n\n"
                    "Spiega dove vuoi spostare questa sezione nella struttura.\n"
                    "Esempio: `Sposta questa sezione prima delle conclusioni, subito dopo l'analisi di mercato`.\n\n"
                    "Puoi scrivere `indietro` per cambiare azione oppure `torna al menu` per uscire da questa modifica."
                ),
            }
        else:
            prompts = {
                "rename": (
                    f"You are editing `{section_name}`.\n"
                    f"Selected action: **{action_label}**.\n\n"
                    "Enter the exact new name for the section or subsection.\n"
                    "Example: `Competitive landscape and 2025 trends`.\n\n"
                    "You can type `back` to change the action or `back to menu` to exit this edit."
                ),
                "add_subsection": (
                    f"You are editing `{section_name}`.\n"
                    f"Selected action: **{action_label}**.\n\n"
                    "Describe the subsection to add and, if useful, the expected content.\n"
                    "Example: `Add a subsection on regional incentives with grants and tax tools`.\n\n"
                    "You can type `back` to change the action or `back to menu` to exit this edit."
                ),
                "remove_subsection": (
                    f"You are editing `{section_name}`.\n"
                    f"Selected action: **{action_label}**.\n\n"
                    "Tell me which subsection should be removed and, if useful, why.\n"
                    "Example: `Remove the regulatory risks subsection because it is out of scope`.\n\n"
                    "You can type `back` to change the action or `back to menu` to exit this edit."
                ),
                "move_section": (
                    f"You are editing `{section_name}`.\n"
                    f"Selected action: **{action_label}**.\n\n"
                    "Explain where this section should be moved in the structure.\n"
                    "Example: `Move this section before the conclusions, right after the market analysis`.\n\n"
                    "You can type `back` to change the action or `back to menu` to exit this edit."
                ),
            }
        return prompts[action_key]

    def _build_section_modification_request(self, section_name: str, action_key: str, details: str) -> str:
        """Create a structured natural-language request for local modifications."""
        action_label = self._section_action_label(action_key)
        if self._is_italian():
            return (
                f"Applica una modifica locale alla struttura del report.\n"
                f"Sezione o sottosezione da modificare: {section_name}\n"
                f"Azione richiesta: {action_label}\n"
                f"Dettagli della modifica: {details}\n"
                "Mantieni invariato il resto della struttura salvo gli aggiustamenti minimi necessari per coerenza."
            )
        return (
            f"Apply a local modification to the report structure.\n"
            f"Target section or subsection: {section_name}\n"
            f"Requested action: {action_label}\n"
            f"Change details: {details}\n"
            "Keep the rest of the structure unchanged except for minimal consistency adjustments."
        )

    def _build_section_confirmation_message(self) -> str:
        """Return the confirmation message for option 2."""
        data = self.wizard_state.get("data", {})
        section_name = data.get("section_name", "")
        action_key = data.get("action_key", "")
        details = data.get("details", "")
        if self._is_italian():
            return (
                "## Modifica Sezione/Sottosezione\n\n"
                "Stai per applicare una modifica locale alla struttura corrente.\n\n"
                f"Sezione selezionata: **{section_name}**\n"
                f"Azione: **{self._section_action_label(action_key)}**\n"
                f"Dettagli: {details}\n\n"
                f"{self._confirm_hint()}\n"
                "Puoi anche scrivere `indietro` per correggere i dettagli o `torna al menu` per annullare questa modifica."
            )
        return (
            "## Modify Section/Subsection\n\n"
            "You are about to apply a local change to the current structure.\n\n"
            f"Selected section: **{section_name}**\n"
            f"Action: **{self._section_action_label(action_key)}**\n"
            f"Details: {details}\n\n"
            f"{self._confirm_hint()}\n"
            "You can also type `back` to revise the details or `back to menu` to cancel this edit."
        )

    def _build_structural_change_prompt(self) -> str:
        """Return the guided prompt for option 3."""
        if self._is_italian():
            return (
                "## Cambia La Struttura Complessiva\n\n"
                "Questa opzione serve per modifiche ampie all'impostazione del report, non per ritocchi locali.\n"
                "Usala se vuoi cambiare l'ordine dei capitoli, il criterio organizzativo o aggiungere/rimuovere intere aree di analisi.\n\n"
                "Esempi validi:\n"
                "- `Sposta l'executive summary all'inizio del report`\n"
                "- `Riorganizza il report per tecnologia invece che per mercato`\n"
                "- `Aggiungi una sezione finale con raccomandazioni operative`\n\n"
                "Descrivi ora la nuova struttura globale che desideri.\n"
                "Puoi scrivere `indietro` per tornare al menu oppure `annulla` per uscire."
            )
        return (
            "## Change The Overall Structure\n\n"
            "Use this option for broad structural changes, not for local edits.\n"
            "Choose it if you want to reorder chapters, change the organizing logic, or add/remove whole analysis areas.\n\n"
            "Valid examples:\n"
            "- `Move the executive summary to the beginning`\n"
            "- `Organize the report by technology instead of market`\n"
            "- `Add a final section with operational recommendations`\n\n"
            "Describe the new global structure you want.\n"
            "You can type `back` to return to the menu or `cancel` to exit."
        )

    def _build_structural_change_confirmation(self) -> str:
        """Return the confirmation message for option 3."""
        change_request = self.wizard_state.get("data", {}).get("change_request", "")
        if self._is_italian():
            return (
                "## Conferma Modifica Complessiva\n\n"
                "Stai per applicare una modifica ampia alla struttura del report.\n\n"
                f"Richiesta: {change_request}\n\n"
                f"{self._confirm_hint()}\n"
                "Puoi anche scrivere `indietro` per riscrivere la richiesta o `torna al menu` per annullare."
            )
        return (
            "## Confirm Overall Structural Change\n\n"
            "You are about to apply a broad change to the report structure.\n\n"
            f"Request: {change_request}\n\n"
            f"{self._confirm_hint()}\n"
            "You can also type `back` to rewrite the request or `back to menu` to cancel."
        )

    def _return_to_menu_response(self) -> Dict[str, Any]:
        """Return a standardized response that brings the user back to the main menu."""
        self._reset_wizard_state()
        menu_text = self.present_scoping_options()
        return {
            "status": "returned_to_menu",
            "message": menu_text,
            "scoping_options": menu_text
        }
    
    def handle_database_table_addition(self) -> Tuple[str, List[Dict[str, Any]]]:
        """Handle option 1: Add database tables to the report."""
        # COMMENTO: Gestisce handle database table addition.
        schema_info = self.get_available_tables_schema()

        # Store schema info for later table number mapping
        self.current_schema_info = schema_info

        schema_display = "Tabelle QA-local disponibili per il report:\n\n" if self._is_italian() else "Available QA-local tables for the report:\n\n"
        for i, table_info in enumerate(schema_info, 1):
            if 'error' in table_info:
                schema_display += f"Errore: {table_info['error']}\n" if self._is_italian() else f"Error: {table_info['error']}\n"
            else:
                table_name = table_info.get('table_name', f'Table_{i}')
                description = table_info.get('description', 'Descrizione non disponibile' if self._is_italian() else 'Description not available')
                schema_display += f"{i}. **{table_name}**\n   {description}\n\n"

        if self._is_italian():
            schema_display += "\nQuali tabelle vuoi includere nel report? Puoi indicare uno o piu numeri o nomi separati da virgola.\n"
            schema_display += f"{self._back_hint()}\n\nScrivi il nome o il numero della tabella:"
        else:
            schema_display += "\nWhich tables do you want to include in the report? You can enter one or more numbers or names separated by commas.\n"
            schema_display += f"{self._back_hint()}\n\nEnter the table name or number:"

        return schema_display, schema_info
    
    def _resolve_table_names(self, selected_inputs: List[str]) -> List[str]:
        """Convert user input (table numbers or names) to actual table names."""
        # COMMENTO: Gestisce resolve table names.
        resolved_tables = []

        for input_val in selected_inputs:
            input_val = input_val.strip()

            # Check if it's a number
            if input_val.isdigit():
                table_num = int(input_val)
                # Convert to 0-indexed
                if 1 <= table_num <= len(self.current_schema_info):
                    table_info = self.current_schema_info[table_num - 1]
                    table_name = table_info.get('table_name', input_val)
                    resolved_tables.append(table_name)
                else:
                    # Number out of range, use as-is
                    resolved_tables.append(input_val)
            else:
                # Already a table name
                resolved_tables.append(input_val)

        return resolved_tables

    def integrate_selected_tables(self, selected_tables: List[str]) -> str:
        """Integrate selected tables into the current report structure."""
        # COMMENTO: Gestisce integrate selected tables.
        if not self.current_structure:
            return "Errore: nessuna struttura disponibile in memoria." if self._is_italian() else "Error: no structure available in memory."

        # Resolve table numbers to actual table names
        resolved_tables = self._resolve_table_names(selected_tables)

        integration_prompt = f"""
You are tasked with integrating new database tables into an existing report structure.

Current Report Structure:
{self.current_structure}

Selected Tables to Integrate: {', '.join(resolved_tables)}

Instructions:
1. Analyze each selected table using get_attributes_by_table to understand its columns
2. Determine the most appropriate sections/subsections where each table's data would fit
3. Update the Data & Visualization sections to include these new tables
4. Ensure the integration maintains the report's coherence and flow
5. Add new subsections if necessary to accommodate the new data

Generate the updated report structure with the integrated tables.
Respond in the same language configured for the current report session.
"""

        try:
            messages = [SystemMessage(content=integration_prompt)]

            # Get table details for each selected table
            for table in resolved_tables:
                try:
                    # get_attributes_by_table expects a string table name
                    table_details = get_attributes_by_table.invoke(table)
                    messages.append(HumanMessage(content=f"Table details for {table}: {table_details}"))
                except Exception as e:
                    messages.append(HumanMessage(content=f"Error retrieving details for {table}: {str(e)}"))
            
            response = self.llm.invoke(messages)
            updated_structure = response.content
            
            # Update stored structure
            self.current_structure = updated_structure
            self.memory.add_user_message(f"Integrated tables: {', '.join(resolved_tables)}")
            self.memory.add_ai_message(f"Updated structure with integrated tables")

            return updated_structure

        except Exception as e:
            return f"Error integrating tables: {str(e)}"

    def _handle_option_one_followup(self, user_input: str) -> Dict[str, Any]:
        """Handle follow-up input for database-table selection."""
        if self._is_menu_command(user_input) or self._is_back_command(user_input):
            return self._return_to_menu_response()

        selected_tables = [t.strip() for t in user_input.split(",") if t.strip()]
        if not selected_tables:
            return {
                "status": "awaiting_table_selection",
                "message": (
                    "Non ho riconosciuto nessuna tabella valida. Inserisci uno o piu numeri o nomi separati da virgola.\n\n"
                    f"{self._back_hint()}"
                ) if self._is_italian() else (
                    "I could not identify any valid table. Enter one or more table numbers or names separated by commas.\n\n"
                    f"{self._back_hint()}"
                )
            }

        updated_structure = self.integrate_selected_tables(selected_tables)
        self._reset_wizard_state()
        return {
            "status": "structure_updated",
            "updated_structure": updated_structure,
            "scoping_options": self.present_scoping_options()
        }
    
    def handle_section_modification(self, modification_request: str) -> str:
        """Handle option 2: Modify sections/subsections."""
        # COMMENTO: Gestisce handle section modification.
        if not self.current_structure:
            return "Errore: nessuna struttura disponibile in memoria." if self._is_italian() else "Error: no structure available in memory."

        modification_prompt = f"""
You are tasked with modifying sections/subsections in an existing report structure.

Current Report Structure:
{self.current_structure}

Modification Request: {modification_request}

Instructions:
1. Carefully analyze the modification request
2. Identify which sections/subsections need to be changed, added, or removed
3. Make the requested modifications while maintaining report coherence
4. Update Data & Visualization sections as needed
5. Ensure the modified structure follows the same format and quality standards

Generate the updated report structure with the requested modifications.
Respond in the same language configured for the current report session.
"""

        try:
            messages = [
                SystemMessage(content=modification_prompt),
                HumanMessage(content=f"Apply this modification: {modification_request}")
            ]
            
            response = self.llm.invoke(messages)
            updated_structure = response.content
            
            # Update stored structure
            self.current_structure = updated_structure
            self.memory.add_user_message(f"Section modification: {modification_request}")
            self.memory.add_ai_message(f"Updated structure with section modifications")
            
            return updated_structure

        except Exception as e:
            return f"Error modifying sections: {str(e)}"
    
    def handle_structural_changes(self, change_request: str) -> str:
        """Handle option 3: Make structural changes."""
        # COMMENTO: Gestisce handle structural changes.
        if not self.current_structure:
            return "Errore: nessuna struttura disponibile in memoria." if self._is_italian() else "Error: no structure available in memory."

        structural_prompt = f"""
You are tasked with making structural changes to an existing report structure.

Current Report Structure:
{self.current_structure}

Change Request: {change_request}

Instructions:
1. Analyze the structural change request (e.g., reordering sections, changing format, adding new analysis types)
2. Implement the requested changes while preserving content quality
3. Update all affected sections consistently
4. Maintain proper Data & Visualization blocks
5. Ensure the new structure is logically organized and flows well

Generate the updated report structure with the requested structural changes.
Respond in the same language configured for the current report session.
"""

        try:
            messages = [
                SystemMessage(content=structural_prompt),
                HumanMessage(content=f"Apply this structural change: {change_request}")
            ]
            
            response = self.llm.invoke(messages)
            updated_structure = response.content
            
            # Update stored structure
            self.current_structure = updated_structure
            self.memory.add_user_message(f"Structural change: {change_request}")
            self.memory.add_ai_message(f"Updated structure with structural changes")
            
            return updated_structure

        except Exception as e:
            return f"Error making structural changes: {str(e)}"

    def _handle_option_two_followup(self, user_input: str) -> Dict[str, Any]:
        """Handle follow-up input for guided section modifications."""
        if self._is_menu_command(user_input):
            return self._return_to_menu_response()

        step = self.wizard_state.get("step")
        data = self.wizard_state.setdefault("data", {})

        if step == "section_target":
            if self._is_back_command(user_input):
                return self._return_to_menu_response()
            data["section_name"] = user_input.strip()
            self.wizard_state["step"] = "action"
            return {
                "status": "awaiting_modification_action",
                "message": (
                    "## Modifica Sezione/Sottosezione\n\n"
                    "Hai scelto di applicare una modifica locale a una parte specifica del report.\n"
                    "Questo flusso serve per ritocchi mirati, senza ripensare l'intera struttura.\n\n"
                    f"Sezione o sottosezione selezionata: **{data['section_name']}**\n\n"
                    f"{self._build_section_action_options()}\n\n"
                    "Puoi scrivere `indietro` per cambiare sezione oppure `torna al menu` per uscire."
                ) if self._is_italian() else (
                    "## Modify Section/Subsection\n\n"
                    "You chose to apply a local change to a specific part of the report.\n"
                    "Use this flow for targeted edits, without redesigning the whole structure.\n\n"
                    f"Selected section or subsection: **{data['section_name']}**\n\n"
                    f"{self._build_section_action_options()}\n\n"
                    "You can type `back` to change the section or `back to menu` to exit."
                )
            }

        if step == "action":
            if self._is_back_command(user_input):
                self.wizard_state["step"] = "section_target"
                data.pop("action_key", None)
                return {
                    "status": "awaiting_modification_target",
                    "message": (
                        "Indica di nuovo quale sezione o sottosezione vuoi modificare.\n"
                        "Esempi: `Sezione 2 - Analisi di mercato`, `2.3 Rischi principali`, `Conclusioni`.\n\n"
                        "Puoi scrivere `torna al menu` per uscire da questa modifica."
                    ) if self._is_italian() else (
                        "Tell me again which section or subsection you want to modify.\n"
                        "Examples: `Section 2 - Market analysis`, `2.3 Main risks`, `Conclusions`.\n\n"
                        "You can type `back to menu` to leave this edit."
                    )
                }
            action_key = self._map_section_action(user_input)
            if not action_key:
                return {
                    "status": "awaiting_modification_action",
                    "message": (
                        f"{self._build_section_action_options()}\n\n"
                        "Non ho riconosciuto l'azione. Rispondi con `1-4` oppure con il nome dell'azione.\n"
                        "Puoi scrivere `indietro` per cambiare sezione."
                    ) if self._is_italian() else (
                        f"{self._build_section_action_options()}\n\n"
                        "I could not recognize that action. Reply with `1-4` or with the action name.\n"
                        "You can type `back` to change the section."
                    )
                }
            data["action_key"] = action_key
            self.wizard_state["step"] = "details"
            return {
                "status": "awaiting_modification_details",
                "message": self._build_section_details_prompt(data["section_name"], action_key)
            }

        if step == "details":
            if self._is_back_command(user_input):
                self.wizard_state["step"] = "action"
                data.pop("details", None)
                return {
                    "status": "awaiting_modification_action",
                    "message": (
                        f"Sezione selezionata: **{data.get('section_name', '')}**\n\n"
                        f"{self._build_section_action_options()}\n\n"
                        "Scegli una nuova azione oppure scrivi `torna al menu` per uscire."
                    ) if self._is_italian() else (
                        f"Selected section: **{data.get('section_name', '')}**\n\n"
                        f"{self._build_section_action_options()}\n\n"
                        "Choose a new action or type `back to menu` to exit."
                    )
                }
            data["details"] = user_input.strip()
            self.wizard_state["step"] = "confirm"
            return {
                "status": "awaiting_modification_confirmation",
                "message": self._build_section_confirmation_message()
            }

        if step == "confirm":
            if self._is_back_command(user_input):
                self.wizard_state["step"] = "details"
                return {
                    "status": "awaiting_modification_details",
                    "message": self._build_section_details_prompt(
                        data.get("section_name", ""),
                        data.get("action_key", "rename")
                    )
                }
            if not self._is_confirm_command(user_input):
                return {
                    "status": "awaiting_modification_confirmation",
                    "message": (
                        f"{self._build_section_confirmation_message()}\n\n"
                        "Per applicare davvero la modifica, scrivi `conferma`."
                    ) if self._is_italian() else (
                        f"{self._build_section_confirmation_message()}\n\n"
                        "Type `confirm` to apply the change."
                    )
                }

            modification_request = self._build_section_modification_request(
                data.get("section_name", ""),
                data.get("action_key", ""),
                data.get("details", "")
            )
            updated_structure = self.handle_section_modification(modification_request)
            self._reset_wizard_state()
            return {
                "status": "structure_updated",
                "updated_structure": updated_structure,
                "scoping_options": self.present_scoping_options()
            }

        return self._return_to_menu_response()

    def _handle_option_three_followup(self, user_input: str) -> Dict[str, Any]:
        """Handle follow-up input for guided overall structural changes."""
        if self._is_menu_command(user_input):
            return self._return_to_menu_response()

        step = self.wizard_state.get("step")
        data = self.wizard_state.setdefault("data", {})

        if step == "change_request":
            if self._is_back_command(user_input):
                return self._return_to_menu_response()
            data["change_request"] = user_input.strip()
            self.wizard_state["step"] = "confirm"
            return {
                "status": "awaiting_change_confirmation",
                "message": self._build_structural_change_confirmation()
            }

        if step == "confirm":
            if self._is_back_command(user_input):
                self.wizard_state["step"] = "change_request"
                return {
                    "status": "awaiting_change_details",
                    "message": self._build_structural_change_prompt()
                }
            if not self._is_confirm_command(user_input):
                return {
                    "status": "awaiting_change_confirmation",
                    "message": (
                        f"{self._build_structural_change_confirmation()}\n\n"
                        "Per applicare davvero la modifica, scrivi `conferma`."
                    ) if self._is_italian() else (
                        f"{self._build_structural_change_confirmation()}\n\n"
                        "Type `confirm` to apply the change."
                    )
                }

            updated_structure = self.handle_structural_changes(data.get("change_request", ""))
            self._reset_wizard_state()
            return {
                "status": "structure_updated",
                "updated_structure": updated_structure,
                "scoping_options": self.present_scoping_options()
            }

        return self._return_to_menu_response()
    
    def finalize_structure(self) -> Dict[str, Any]:
        """Handle option 4: Finalize the report structure."""
        # COMMENTO: Gestisce finalize structure.
        print(f"\n🔍 [ScopingAgent] finalize_structure called")
        print(f"🔍 [ScopingAgent] current_structure exists: {self.current_structure is not None}")
        if self.current_structure:
            print(f"🔍 [ScopingAgent] current_structure length: {len(self.current_structure)} chars")
            print(f"🔍 [ScopingAgent] First 200 chars: {self.current_structure[:200]}")

        if not self.current_structure:
            return {"status": "error", "error_message": "Nessuna struttura in memoria da confermare." if self._is_italian() else "No structure in memory to finalize."}

        # Parse the text structure into JSON format
        print(f"🔍 [ScopingAgent] Parsing structure to JSON...")
        structured_json = self._parse_structure_to_json(self.current_structure)

        # Validate that sections were parsed
        sections_count = len(structured_json.get("sections", []))
        print(f"🔍 [ScopingAgent] Parsed {sections_count} sections")

        if sections_count == 0:
            print(f"🔍 [ScopingAgent] ⚠️  WARNING: No sections parsed from structure!")
            print(f"🔍 [ScopingAgent] Dumping full structure text:")
            print("=" * 80)
            print(self.current_structure)
            print("=" * 80)
            return {
                "status": "error",
                "error_message": f"Failed to parse structure: no sections found. Structure text has {len(self.current_structure)} chars but parser extracted 0 sections. This may indicate a format mismatch.",
                "raw_structure": self.current_structure[:500]
            }

        # Create final structure package
        final_structure = {
            "status": "success",
            "final_report_structure": self.current_structure,  # Keep text version
            "structured_json": structured_json,  # Add JSON version
            "metadata": {
                **self.structure_metadata,
                "scoping_completed": True,
                "modification_history": [msg.content for msg in self.memory.messages[-10:]],
                "finalized_at": str(datetime.now()),
                "format": "json_and_text",
                "output_language": self.structure_metadata.get("output_language", "English")  # Preserve language
            }
        }

        print(f"🔍 [ScopingAgent] ✅ Finalization successful with {sections_count} sections")

        # Clear memory for next session if needed
        self.memory.add_ai_message("Structure finalized and ready for report generation")

        return final_structure
    
    def _parse_structure_to_json(self, structure_text: str) -> Dict[str, Any]:
        """Parse the text structure into a JSON format for the reporting agent."""
        # COMMENTO: Analizza structure to json.
        import re

        structured_json = {
            "report_title": "",
            "sections": []
        }

        if not structure_text or not structure_text.strip():
            return structured_json

        lines = structure_text.split('\n')
        current_section = None
        current_subsection = None
        in_content_guidance = False
        in_data_viz = False
        current_paragraph = []
        current_section_paragraph = []  # For section-level paragraphs
        
        for line in lines:
            line = line.strip()

            # Skip empty lines in certain contexts
            if not line:
                # End of paragraph for subsection
                if current_paragraph and current_subsection:
                    current_subsection["paragraphs"].append(' '.join(current_paragraph))
                    current_paragraph = []
                # End of paragraph for section-level
                elif current_section_paragraph and current_section:
                    current_section["paragraphs"].append(' '.join(current_section_paragraph))
                    current_section_paragraph = []
                continue

            # Report title - handle both "# Title" and plain title at the start
            if line.startswith('# '):
                structured_json["report_title"] = line.replace('# ', '').strip()
                in_content_guidance = False
                in_data_viz = False
            elif not structured_json["report_title"] and not current_section and not line.startswith('Section') and not re.match(r'^\d+\.', line):
                # First non-empty line that's not a section is likely the title
                structured_json["report_title"] = line
                in_content_guidance = False
                in_data_viz = False

            # Main section - handle both "## Section N" and "Section N"
            elif line.startswith('## ') or (line.startswith('Section ') and '–' in line):
                # Save any pending subsection
                if current_subsection and current_section:
                    if current_paragraph:
                        current_subsection["paragraphs"].append(' '.join(current_paragraph))
                        current_paragraph = []
                    current_section["subsections"].append(current_subsection)
                    current_subsection = None

                # Save any section-level paragraphs to current section before creating new section
                if current_section and current_section_paragraph:
                    current_section["paragraphs"].append(' '.join(current_section_paragraph))
                    current_section_paragraph = []

                # Save any pending section
                if current_section:
                    structured_json["sections"].append(current_section)

                section_title = line.replace('## ', '').strip()
                current_section = {
                    "section_title": section_title,
                    "subsections": [],
                    "paragraphs": []  # Add paragraphs field for section-level content
                }
                in_content_guidance = False
                in_data_viz = False

            # Subsection - handle both "### N.1" and "N.1"
            elif line.startswith('### ') or re.match(r'^\d+\.\d+\s', line):
                # Save any section-level paragraphs before starting subsection
                if current_section_paragraph and current_section:
                    current_section["paragraphs"].append(' '.join(current_section_paragraph))
                    current_section_paragraph = []

                # Save any pending paragraph
                if current_paragraph and current_subsection:
                    current_subsection["paragraphs"].append(' '.join(current_paragraph))
                    current_paragraph = []

                # Save any pending subsection
                if current_subsection and current_section:
                    current_section["subsections"].append(current_subsection)
                
                subsection_title = line.replace('### ', '').strip()
                current_subsection = {
                    "subsection_title": subsection_title,
                    "paragraphs": [],
                    "content_guidance": [],
                    "data_visualization": None  # Will be created only if visualization data is found
                }
                in_content_guidance = False
                in_data_viz = False
            
            # Content Guidance header (handle various formats)
            elif any(label in line.lower() for label in ['content guidance', 'content_guidance']):
                # Save pending paragraph
                if current_paragraph and current_subsection:
                    current_subsection["paragraphs"].append(' '.join(current_paragraph))
                    current_paragraph = []
                elif current_section_paragraph and current_section:
                    current_section["paragraphs"].append(' '.join(current_section_paragraph))
                    current_section_paragraph = []
                in_content_guidance = True
                in_data_viz = False
                continue

            # Data & Visualization header (handle various formats)
            elif any(label in line.lower() for label in ['data & visualization', 'data and visualization', 'data_visualization']):
                in_content_guidance = False
                in_data_viz = True
                # Initialize data_visualization block when we encounter the header
                if current_subsection and current_subsection["data_visualization"] is None:
                    current_subsection["data_visualization"] = {
                        "table": "",
                        "columns": {
                            "time": [],
                            "categories": [],
                            "measures": []
                        },
                        "chart_type": "",
                        "chart_focus": "",
                        "notes": []
                    }
                continue
            
            # Parse data visualization items
            elif in_data_viz and line.startswith('- ') and current_subsection:
                # Ensure data_visualization exists before parsing
                if current_subsection["data_visualization"] is None:
                    continue

                content = line[2:].strip()
                if ':' in content:
                    key, value = content.split(':', 1)
                    key = key.strip().lower()
                    value = value.strip()

                    def _split_list(raw: str) -> List[str]:
                        # COMMENTO: Gestisce split list.
                        if not raw or raw.lower() == 'none':
                            return []
                        delimiter = ';' if ';' in raw else ','
                        return [item.strip() for item in raw.split(delimiter) if item.strip()]

                    dv = current_subsection["data_visualization"]

                    if key in {"tables", "table"}:
                        # Store as a single string (not a list) - charting agent expects string
                        dv["table"] = value.strip()
                    elif key in {"time", "time columns", "time column", "time attributes"}:
                        dv["columns"]["time"] = _split_list(value)
                    elif key in {"categories", "category columns", "category"}:
                        dv["columns"]["categories"] = _split_list(value)
                    elif key in {"measures", "measure columns", "measure"}:
                        dv["columns"]["measures"] = _split_list(value)
                    elif key in {"chart type", "chart"}:
                        dv["chart_type"] = value
                    elif key in {"chart focus"}:
                        dv["chart_focus"] = value
                    elif key in {"notes"}:
                        dv["notes"] = [] if value.lower() == 'none' else _split_list(value)
                    else:
                        dv["notes"].append(f"{key}: {value}")
                else:
                    current_subsection["data_visualization"]["notes"].append(content)
            
            # Parse content guidance bullets
            elif in_content_guidance and line.startswith('- ') and current_subsection:
                guidance = line.replace('- ', '').strip()
                current_subsection["content_guidance"].append(guidance)
            
            # Skip certain meta lines and labels
            elif any(skip in line for skip in ['Section Suggestions', 'Validation notes', 'If you want', 'Generate the SQL', 'Produce a sample']):
                in_content_guidance = False
                in_data_viz = False
                continue

            # Skip standalone labels like "Summary:" or "Description:"
            elif line.lower() in ['summary:', 'description:', 'overview:', 'details:']:
                continue

            # Regular paragraph text for subsections OR section-level paragraphs
            elif not line.startswith('- ') and not in_content_guidance and not in_data_viz:
                # Skip numbered lists that are not part of content
                if re.match(r'^\d+\)', line):
                    continue
                # Build paragraph
                if line and not line.startswith('Columns:'):
                    if current_subsection:
                        # We're in a subsection, add to subsection paragraph
                        current_paragraph.append(line)
                    elif current_section:
                        # We're in a section but NOT in a subsection, add to section-level paragraph
                        current_section_paragraph.append(line)
        
        # Save any final pending items
        if current_paragraph and current_subsection:
            current_subsection["paragraphs"].append(' '.join(current_paragraph))

        if current_section_paragraph and current_section:
            current_section["paragraphs"].append(' '.join(current_section_paragraph))

        if current_subsection and current_section:
            current_section["subsections"].append(current_subsection)

        if current_section:
            structured_json["sections"].append(current_section)

        # Post-processing: Extract measures from notes if measures list is empty
        for section in structured_json.get("sections", []):
            for subsection in section.get("subsections", []):
                dv = subsection.get("data_visualization", {})
                if not dv:
                    continue

                measures = dv.get("columns", {}).get("measures", [])
                notes = dv.get("notes", [])

                # If measures is empty, try to extract from notes
                if not measures and notes:
                    for note in notes:
                        note_lower = note.lower() if isinstance(note, str) else ""
                        # Look for patterns like "measure column: cd_Incid" or "measures: cd_Incid"
                        if "measure" in note_lower:
                            # Extract column name after "measure column:" or "measures:"
                            match = re.search(r'measure[s]?\s*(?:column[s]?)?\s*:\s*([a-zA-Z0-9_(),\s-]+)', note_lower, re.IGNORECASE)
                            if match:
                                measure_text = match.group(1).strip()
                                # Remove parenthetical descriptions like "(use COUNT)"
                                measure_text = re.sub(r'\([^)]+\)', '', measure_text).strip()
                                # Split by comma if multiple
                                measure_cols = [m.strip() for m in measure_text.split(',') if m.strip()]
                                if measure_cols:
                                    dv["columns"]["measures"] = measure_cols
                                    print(f"      ℹ️ Extracted measures from notes: {measure_cols}")
                                    break

        return structured_json
    
    def run_scoping_session(
        self,
        initial_brief: str,
        years: Optional[str] = None,
        output_language: str = "English",
        use_default_prompt: bool = True
    ) -> Dict[str, Any]:
        """Run the complete scoping session workflow."""
        # COMMENTO: Esegue scoping session.
        try:
            # Step 1: Generate initial structure using StructureAgent
            initial_result = self.structure_agent.create_structure(
                report_brief=initial_brief,
                years=years,
                output_language=output_language,
                use_default_prompt=use_default_prompt
            )

            if initial_result.get("status") != "success":
                return initial_result

            # Step 2: Store structure in memory
            initial_structure = initial_result["report_structure"]
            metadata = initial_result["input_parameters"]
            metadata["output_language"] = output_language  # Store language for reporting agent
            self.store_structure_in_memory(initial_structure, metadata)
            
            # Return initial structure and scoping options
            return {
                "status": "scoping_ready",
                "initial_structure": initial_structure,
                "scoping_options": self.present_scoping_options(),
                "message": "Struttura iniziale generata e salvata. Scegli il prossimo passaggio." if self._is_italian() else "Initial structure generated and saved. Select the next step."
            }
            
        except Exception as e:
            return {"status": "error", "error_message": str(e)}
    
    def process_scoping_choice(self, choice: str, additional_input: str = "") -> Dict[str, Any]:
        """Process user's scoping choice and return appropriate response."""
        # COMMENTO: Gestisce process scoping choice.
        try:
            choice = choice.strip()
             
            if choice == ScopingOption.ADD_DATABASE_TABLE.value:
                self._start_wizard(choice, "table_selection")
                schema_display, schema_info = self.handle_database_table_addition()
                return {
                    "status": "awaiting_table_selection",
                    "message": schema_display,
                    "available_tables": schema_info
                }
            
            elif choice == ScopingOption.MODIFY_SECTION.value:
                self._start_wizard(choice, "section_target")
                return {
                    "status": "awaiting_modification_target",
                    "message": (
                        "## Modifica Sezione/Sottosezione\n\n"
                        "Qui puoi intervenire su una parte specifica della struttura, senza cambiare l'impostazione generale del report.\n"
                        "Ad esempio puoi rinominare una sezione, aggiungere una sottosezione, rimuoverne una o spostare un capitolo.\n\n"
                        "Indica quale sezione o sottosezione vuoi modificare.\n"
                        "Esempi: `Sezione 2 - Analisi di mercato`, `2.3 Rischi principali`, `Conclusioni`.\n\n"
                        "Puoi scrivere `indietro` per tornare al menu oppure `annulla` per uscire."
                    ) if self._is_italian() else (
                        "## Modify Section/Subsection\n\n"
                        "Use this option to edit one specific part of the outline without redesigning the full report.\n"
                        "For example, you can rename a section, add a subsection, remove one, or move a chapter.\n\n"
                        "Tell me which section or subsection you want to modify.\n"
                        "Examples: `Section 2 - Market analysis`, `2.3 Main risks`, `Conclusions`.\n\n"
                        "You can type `back` to return to the menu or `cancel` to exit."
                    )
                }
            
            elif choice == ScopingOption.STRUCTURAL_CHANGES.value:
                self._start_wizard(choice, "change_request")
                return {
                    "status": "awaiting_change_details",
                    "message": self._build_structural_change_prompt()
                }
            
            elif choice == ScopingOption.FINALIZE.value:
                self._reset_wizard_state()
                final_result = self.finalize_structure()
                return final_result
            
            else:
                return {
                    "status": "invalid_choice",
                    "message": "Scelta non valida. Seleziona 1, 2, 3 o 4." if self._is_italian() else "Invalid choice. Select 1, 2, 3, or 4.",
                    "scoping_options": self.present_scoping_options()
                }
                
        except Exception as e:
            return {"status": "error", "error_message": str(e)}

    def process_scoping_input(self, user_input: str) -> Dict[str, Any]:
        """Route one user input according to the active wizard state."""
        # COMMENTO: Interpreta ogni input in base allo stato attivo del wizard.
        cleaned_input = str(user_input or "").strip()

        if not cleaned_input:
            return {
                "status": "invalid_choice",
                "message": "Inserisci una scelta valida o una richiesta di modifica." if self._is_italian() else "Please enter a valid choice or change request.",
                "scoping_options": self.present_scoping_options()
            }

        if not self.wizard_state.get("active"):
            if cleaned_input in {"1", "2", "3", "4"}:
                return self.process_scoping_choice(cleaned_input)
            menu_text = self.present_scoping_options()
            return {
                "status": "invalid_choice",
                "message": (
                    "Sei ancora nel wizard del report generator. Inserisci `1`, `2`, `3` o `4` per scegliere il prossimo passo.\n\n"
                    f"{menu_text}"
                ) if self._is_italian() else (
                    "You are still inside the report-generator wizard. Enter `1`, `2`, `3`, or `4` to choose the next step.\n\n"
                    f"{menu_text}"
                ),
                "scoping_options": menu_text
            }

        active_choice = self.wizard_state.get("choice")

        if active_choice == ScopingOption.ADD_DATABASE_TABLE.value:
            return self._handle_option_one_followup(cleaned_input)
        if active_choice == ScopingOption.MODIFY_SECTION.value:
            return self._handle_option_two_followup(cleaned_input)
        if active_choice == ScopingOption.STRUCTURAL_CHANGES.value:
            return self._handle_option_three_followup(cleaned_input)

        return self._return_to_menu_response()
    
    def get_current_structure(self) -> Optional[str]:
        """Get the current structure from memory."""
        # COMMENTO: Restituisce current structure.
        return self.current_structure
    
    def get_memory_summary(self) -> List[str]:
        """Get a summary of the conversation history."""
        # COMMENTO: Restituisce memory summary.
        return [msg.content for msg in self.memory.messages[-5:]]

    def create_report_structure(self, user_prompt: str, years: Optional[str] = None,
                               output_language: str = "English") -> Dict[str, Any]:
        """Create report structure in a single step (non-interactive mode)."""
        # COMMENTO: Crea report structure.
        try:
            # Generate initial structure using StructureAgent
            result = self.structure_agent.create_structure(
                report_brief=user_prompt,
                years=years,
                output_language=output_language
            )

            if result.get("status") != "success":
                return result

            # Store structure in memory
            structure_text = result["report_structure"]
            metadata = result["input_parameters"]
            self.store_structure_in_memory(structure_text, metadata)

            # Parse to JSON and return finalized structure
            structured_json = self._parse_structure_to_json(structure_text)

            return {
                "status": "success",
                "final_report_structure": structure_text,
                "structured_json": structured_json,
                "metadata": {
                    **metadata,
                    "mode": "non-interactive",
                    "created_at": str(datetime.now())
                }
            }

        except Exception as e:
            return {"status": "error", "error_message": str(e)}


def create_scoping_agent() -> ScopingAgent:
    """Factory function to create a ScopingAgent instance."""
    # COMMENTO: Crea scoping agent.
    return ScopingAgent()
