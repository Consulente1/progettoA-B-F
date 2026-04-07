import React, { useEffect, useMemo, useRef, useState } from "react";

const DOC_ANALYSIS_MODES = [
  { value: "textual", label: "Testuale" },
  { value: "numeric", label: "Numerica" },
  { value: "hybrid", label: "Ibrida" },
];

const PORTAL_CATEGORY_OPTIONS = [
  "Pubblicazioni",
  "Brevetti",
  "Prototipi",
  "Risultati di progetto",
  "Altro",
];

const PORTAL_CATEGORY_INFO = {
  Pubblicazioni: "Articoli, paper, report o contributi editoriali destinati alla lettura e alla citazione.",
  Brevetti: "Titoli di proprieta industriale o domande di brevetto con metadati utili a identificarne stato e titolarita.",
  Prototipi: "Output sperimentali, dimostratori o proof of concept condivisi come evidenza tecnica di sviluppo.",
  "Risultati di progetto": "Deliverable, output di ricerca, dataset o materiali finali prodotti nell'ambito di un progetto.",
  Altro: "Usa questa voce quando il contenuto non rientra nelle categorie standard e va descritto in modo specifico.",
};

const PORTAL_ACCESS_RIGHT_OPTIONS = [
  { value: "restricted", label: "Uso interno / solo Hub" },
  { value: "open_access", label: "Open Access" },
  { value: "embargoed", label: "Open Access con embargo" },
];

const PORTAL_ACCESS_RIGHT_INFO = {
  restricted: "Il contenuto resta ad accesso riservato e non viene esposto pubblicamente agli altri utenti del portale.",
  open_access: "Il contenuto puo essere reso pubblicamente accessibile con licenza e condizioni di riuso chiaramente dichiarate.",
  embargoed: "Il contenuto e destinato all'accesso aperto, ma solo dopo una certa data o al termine di un periodo di embargo.",
};

const PORTAL_LICENSE_OPTIONS = [
  "CC BY 4.0",
  "CC BY-SA 4.0",
  "CC BY-NC 4.0",
  "CC BY-NC-SA 4.0",
  "CC0 1.0",
  "Altro",
];

const PORTAL_LICENSE_INFO = {
  "CC BY 4.0": "Consente riuso, modifica e redistribuzione anche commerciale, purche venga attribuita correttamente la fonte.",
  "CC BY-SA 4.0": "Consente riuso e modifica, ma impone che le opere derivate siano distribuite con la stessa licenza.",
  "CC BY-NC 4.0": "Consente riuso e adattamento solo per finalita non commerciali, con obbligo di attribuzione.",
  "CC BY-NC-SA 4.0": "Unisce il vincolo non commerciale all'obbligo di mantenere la stessa licenza sulle opere derivate.",
  "CC0 1.0": "Rinuncia il piu possibile ai diritti esclusivi e abilita il riuso piu ampio possibile, quasi da pubblico dominio.",
  Altro: "Usa questa voce se il contenuto segue una licenza diversa, un accordo con editore o un regime di riuso personalizzato.",
};

const NAV_ITEMS = [
  { id: "home", label: "Home" },
  { id: "competenze", label: "Q&A Competenze" },
  { id: "library", label: "Libreria documentale" },
  { id: "library-qa", label: "Q&A Libreria" },
  { id: "report-agent", label: "Report Agent" },
  { id: "analytics-lab", label: "Analisi dati" },
  { id: "questionnaires", label: "Questionari" },
  { id: "hub-network", label: "Hub e utenti" },
];

const GUIDED_ACTIONS = [
  { key: "similarity", label: "1. Priorita simili" },
  { key: "collaboration", label: "2. Collaborazioni FRT" },
  { key: "competences", label: "3. Competenze EU" },
  { key: "competence_table", label: "4. Tabella competenze" },
  { key: "interest", label: "5. Livello di interesse" },
  { key: "overlap", label: "6. Sovrapposizioni" },
];

async function api(path, options = {}) {
  const headers = new Headers(options.headers || {});
  const requestOptions = { method: options.method || "GET", headers };
  const controller = typeof AbortController !== "undefined" ? new AbortController() : null;
  let timeoutHandle = null;

  if (options.json !== undefined) {
    headers.set("Content-Type", "application/json");
    requestOptions.body = JSON.stringify(options.json);
  } else if (options.body !== undefined) {
    requestOptions.body = options.body;
  }
  if (controller) {
    requestOptions.signal = controller.signal;
  }
  if (controller && Number(options.timeout_ms) > 0) {
    timeoutHandle = window.setTimeout(() => controller.abort(), Number(options.timeout_ms));
  }

  try {
    const response = await fetch(path, requestOptions);
    const isJson = response.headers.get("content-type")?.includes("application/json");
    const payload = isJson ? await response.json().catch(() => ({})) : null;
    if (!response.ok) {
      const detail = payload?.detail ?? payload?.error;
      const message = Array.isArray(detail)
        ? detail.map((item) => item?.msg || item?.message || JSON.stringify(item)).join(" | ")
        : typeof detail === "object" && detail !== null
          ? detail.message || JSON.stringify(detail)
          : detail;
      throw new Error(message || "Richiesta non riuscita");
    }
    return payload;
  } catch (err) {
    if (err?.name === "AbortError") {
      throw new Error("La richiesta ha superato il tempo massimo di attesa. Riprova con una domanda piu mirata.");
    }
    throw err;
  } finally {
    if (timeoutHandle) {
      window.clearTimeout(timeoutHandle);
    }
  }
}

async function downloadChatDocx({ title, content, source }) {
  const response = await fetch("/api/chat/export-docx", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ title, content, source }),
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => ({}));
    throw new Error(payload?.detail || payload?.error || "Export DOCX non riuscito");
  }
  const blob = await response.blob();
  const disposition = response.headers.get("content-disposition") || "";
  const match = disposition.match(/filename="([^"]+)"/i);
  const filename = match?.[1] || "risposta_qa_frt.docx";
  const url = window.URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.URL.revokeObjectURL(url);
}

function notifyApp(message, tone = "success") {
  if (typeof window === "undefined") {
    return;
  }
  window.dispatchEvent(
    new CustomEvent("qa-frt-toast", {
      detail: {
        id: `${Date.now()}_${Math.random().toString(36).slice(2, 8)}`,
        message,
        tone,
      },
    }),
  );
}

function notifyLibraryCatalogChanged() {
  if (typeof window === "undefined") {
    return;
  }
  window.dispatchEvent(new CustomEvent("qa-frt-library-catalog-updated"));
}

function isPortalDocument(item) {
  return item?.source_origin === "portal_users" || String(item?.relative_path || "").startsWith("portal::");
}

function isQuestionnaireDocument(item) {
  return item?.source_origin === "questionnaire_docs" || String(item?.relative_path || "").startsWith("questionnaire::");
}

function parseClusterList(value) {
  return String(value || "")
    .split(",")
    .map((item) => item.trim())
    .filter(Boolean);
}

function formatDurationLabel(totalSeconds) {
  const seconds = Math.max(Number(totalSeconds) || 0, 0);
  const minutes = Math.floor(seconds / 60);
  const remainder = seconds % 60;
  return `${String(minutes).padStart(2, "0")}:${String(remainder).padStart(2, "0")}`;
}

function formatEstimatedRangeLabel(seconds) {
  const safe = Math.max(Number(seconds) || 0, 8);
  const min = Math.max(5, Math.round(safe * 0.65));
  const max = Math.round(safe * 1.35);
  return `${min}-${max} sec`;
}

function estimateLibraryQaSeconds({ queryMode = "hybrid", compareMode = false, selectedCount = 1 }) {
  let seconds = compareMode ? 40 : 18;
  if (queryMode === "numeric") {
    seconds += 8;
  } else if (queryMode === "hybrid") {
    seconds += 12;
  }
  if (selectedCount > 1) {
    seconds += Math.min(18, selectedCount * 4);
  }
  return seconds;
}

function estimateCompetenzeSeconds({ guided = false, documentScope = "local_docs" }) {
  let seconds = guided ? 28 : 18;
  if (documentScope !== "local_docs") {
    seconds += 10;
  }
  return seconds;
}

function estimateReportAgentSeconds({ backendStatus = "idle", hasSelectedSource = false }) {
  if (backendStatus === "awaiting_confirmation") {
    return 18;
  }
  if (backendStatus === "generating") {
    return hasSelectedSource ? 210 : 180;
  }
  return hasSelectedSource ? 75 : 60;
}

function buildRagProgressMessage({ area, elapsedSeconds = 0, estimatedSeconds = 20 }) {
  if (elapsedSeconds <= 4) {
    return `${area}: recupero del contesto in corso. Tempo stimato ${formatEstimatedRangeLabel(estimatedSeconds)}.`;
  }
  if (elapsedSeconds <= 12) {
    return `${area}: contesto recuperato, sto preparando la risposta. Trascorsi ${elapsedSeconds} sec su circa ${formatEstimatedRangeLabel(estimatedSeconds)}.`;
  }
  if (elapsedSeconds <= estimatedSeconds) {
    return `${area}: elaborazione in corso. Trascorsi ${elapsedSeconds} sec; il tempo atteso e circa ${formatEstimatedRangeLabel(estimatedSeconds)}.`;
  }
  return `${area}: la richiesta sta ancora lavorando oltre la stima iniziale. Trascorsi ${elapsedSeconds} sec, attendo il completamento o il fallback.`;
}

function buildReportProgressMessage({ elapsedSeconds = 0, estimatedSeconds = 120, backendStatus = "idle" }) {
  if (backendStatus === "generating") {
    if (elapsedSeconds <= 6) {
      return `Report Agent: generazione del report avviata. Tempo stimato ${formatEstimatedRangeLabel(estimatedSeconds)}.`;
    }
    if (elapsedSeconds <= estimatedSeconds) {
      return `Report Agent: report in preparazione. Trascorsi ${elapsedSeconds} sec su circa ${formatEstimatedRangeLabel(estimatedSeconds)}.`;
    }
    return `Report Agent: il report e ancora in generazione oltre la stima iniziale. Trascorsi ${elapsedSeconds} sec, attendo il completamento.`;
  }
  return buildRagProgressMessage({ area: "Report Agent", elapsedSeconds, estimatedSeconds });
}

function ToastViewport({ items, onDismiss }) {
  return (
    <div className="toast-viewport" aria-live="polite" aria-atomic="true">
      {items.map((item) => (
        <div key={item.id} className={`toast-item ${item.tone || "success"}`}>
          <span>{item.message}</span>
          <button type="button" className="toast-close" onClick={() => onDismiss(item.id)} aria-label="Chiudi notifica">
            ×
          </button>
        </div>
      ))}
    </div>
  );
}

function useSessionStorageState(key, initialValue) {
  const [state, setState] = useState(() => {
    try {
      const raw = window.sessionStorage.getItem(key);
      return raw ? JSON.parse(raw) : initialValue;
    } catch {
      return initialValue;
    }
  });

  useEffect(() => {
    try {
      window.sessionStorage.setItem(key, JSON.stringify(state));
    } catch {
      // Ignore storage failures in private mode or restricted contexts.
    }
  }, [key, state]);

  return [state, setState];
}

const SEMANTIC_PROFILE_META = {
  library: {
    label: "Q&A Libreria",
    title: "Configura Semantic Layer per Q&A Libreria",
    saveLabel: "Salva layer Libreria",
    intro:
      "Questo profilo aiuta il motore RAG della Libreria a capire di cosa parla il documento e come leggere eventuali tabelle o fogli Excel.",
    notesLabel: "Istruzioni utili per Q&A Libreria",
    notesPlaceholder:
      "Indica quali domande questo documento puo supportare davvero, quali limiti ha e come interpretare righe, colonne o sezioni.",
  },
  competenze: {
    label: "Q&A Competenze",
    title: "Configura Semantic Layer per Q&A Competenze",
    saveLabel: "Salva layer Competenze",
    intro:
      "Questo profilo serve al motore Competenze per estrarre cluster, soggetti, tecnologie, collaborazioni e segnali utili all'analisi.",
    notesLabel: "Istruzioni utili per Q&A Competenze",
    notesPlaceholder:
      "Descrivi solo segnali verificabili nel documento: competenze, soggetti, tecnologie, collaborazioni, TRL, fabbisogni o limiti di lettura.",
  },
};

const SEMANTIC_SOURCE_GUIDE = {
  document: {
    title: "Profilo documentale",
    helper:
      "Usalo per PDF, DOCX, TXT o documenti in cui il significato sta soprattutto nel testo continuo. Definisci il tema principale e i segnali realmente presenti nel contenuto.",
    primaryLabel: "Tema principale del documento",
    primaryPlaceholder: "Es. mobilita sostenibile, strategia regionale, competenze digitali, fabbisogni formativi",
    secondaryPlaceholder: "Temi secondari separati da virgola, solo se davvero trattati nel documento",
  },
  tabular: {
    title: "Profilo tabellare",
    helper:
      "Usalo per Excel o tabelle strutturate. Seleziona il foglio giusto e assegna alle colonne un ruolo semantico utile al motore.",
    primaryLabel: "Tema principale della tabella o del foglio",
    primaryPlaceholder: "Es. spese per ente, indicatori regionali, soggetti e tecnologie, risultati per cluster",
    secondaryPlaceholder: "Temi secondari separati da virgola, solo se emergono chiaramente dal foglio",
  },
  mixed: {
    title: "Profilo misto",
    helper:
      "Usalo solo se la sorgente combina testo descrittivo e tabella strutturata nello stesso file. Compila comunque i campi che hanno valore reale per il motore.",
    primaryLabel: "Tema principale della sorgente",
    primaryPlaceholder: "Es. report con KPI per cluster, analisi con tabella risultati e commento testuale",
    secondaryPlaceholder: "Temi secondari separati da virgola, se realmente presenti",
  },
};

function parseSemanticTopics(value) {
  return String(value || "")
    .split(",")
    .map((item) => item.trim())
    .filter(Boolean);
}

function validateSemanticConfig(form, profile) {
  const sourceKind = String(form.source_kind || "document");
  const primaryTopic = String(form.primary_topic || "").trim();
  const notes = String(form.notes || "").trim();
  const secondaryTopics = parseSemanticTopics(form.secondary_topics);
  const genericTopics = new Set(["documento", "file", "report", "tabella", "foglio", "dati", "contenuto"]);

  if (primaryTopic.length < 4 || genericTopics.has(primaryTopic.toLowerCase())) {
    return "Inserisci un tema principale specifico e realmente utile al motore, non un'etichetta generica.";
  }
  if (secondaryTopics.length > 8) {
    return "Inserisci al massimo 8 temi secondari davvero utili.";
  }
  if (notes.length < 20) {
    return `Aggiungi istruzioni piu concrete per ${SEMANTIC_PROFILE_META[profile]?.label || "il motore"}: almeno 20 caratteri utili e verificabili.`;
  }

  if (sourceKind === "tabular" || sourceKind === "mixed") {
    if (!String(form.selected_sheet || "").trim()) {
      return "Per una sorgente tabellare devi selezionare il foglio principale.";
    }
    const roles = [
      form.grouping_column,
      form.item_column,
      form.entity_column,
      form.detail_column,
    ].filter(Boolean);
    if (roles.length < 2) {
      return "Per una sorgente tabellare assegna almeno due ruoli semantici a colonne diverse.";
    }
    if (new Set(roles).size !== roles.length) {
      return "Ogni ruolo tabellare deve puntare a una colonna diversa per evitare ambiguita.";
    }
  }

  return "";
}

function App() {
  const [page, setPage] = useState("home");
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [portalPage, setPortalPage] = useState("repository");
  const [portalSession, setPortalSession] = useSessionStorageState("qa_frt_portal_session", null);
  const [portalBootstrap, setPortalBootstrap] = useState({ hubUser: null, users: [] });
  const [toasts, setToasts] = useState([]);
  const [mountedPages, setMountedPages] = useState(["home"]);
  const isPortalApp = typeof window !== "undefined" && window.location.pathname.startsWith("/portal");

  useEffect(() => {
    api("/api/portal/bootstrap")
      .then((data) => setPortalBootstrap({ hubUser: data.hub_user || null, users: data.users || [] }))
      .catch(() => setPortalBootstrap({ hubUser: null, users: [] }));
  }, []);

  useEffect(() => {
    function handleToast(event) {
      const detail = event.detail || {};
      const toast = {
        id: detail.id || `${Date.now()}_${Math.random().toString(36).slice(2, 8)}`,
        message: detail.message || "Operazione riuscita.",
        tone: detail.tone || "success",
      };
      setToasts((current) => [...current, toast]);
      window.setTimeout(() => {
        setToasts((current) => current.filter((item) => item.id !== toast.id));
      }, 3200);
    }
    window.addEventListener("qa-frt-toast", handleToast);
    return () => window.removeEventListener("qa-frt-toast", handleToast);
  }, []);

  useEffect(() => {
    setMountedPages((current) => (current.includes(page) ? current : [...current, page]));
  }, [page]);

  if (isPortalApp) {
    return (
      <>
        <PortalApp
          page={portalPage}
          onChange={setPortalPage}
          session={portalSession}
          onSessionChange={setPortalSession}
          hubUser={portalBootstrap.hubUser}
          users={portalBootstrap.users}
        />
        <ToastViewport items={toasts} onDismiss={(id) => setToasts((current) => current.filter((item) => item.id !== id))} />
      </>
    );
  }

  return (
    <>
      <div className={sidebarCollapsed ? "app-shell collapsed" : "app-shell"}>
        <Sidebar
          page={page}
          onChange={setPage}
          collapsed={sidebarCollapsed}
          onToggle={() => setSidebarCollapsed((current) => !current)}
        />
        <main className="app-main">
          {mountedPages.includes("home") ? (
            <section hidden={page !== "home"} aria-hidden={page !== "home"}>
              <HomePage onChange={setPage} />
            </section>
          ) : null}
          {mountedPages.includes("competenze") ? (
            <section hidden={page !== "competenze"} aria-hidden={page !== "competenze"}>
              <CompetenzePage />
            </section>
          ) : null}
          {mountedPages.includes("library") ? (
            <section hidden={page !== "library"} aria-hidden={page !== "library"}>
              <LibraryPage onChange={setPage} />
            </section>
          ) : null}
          {mountedPages.includes("library-qa") ? (
            <section hidden={page !== "library-qa"} aria-hidden={page !== "library-qa"}>
              <LibraryQaPage />
            </section>
          ) : null}
          {mountedPages.includes("questionnaires") ? (
            <section hidden={page !== "questionnaires"} aria-hidden={page !== "questionnaires"}>
              <HubQuestionnairesPage />
            </section>
          ) : null}
          {mountedPages.includes("report-agent") ? (
            <section hidden={page !== "report-agent"} aria-hidden={page !== "report-agent"}>
              <ReportAgentPage />
            </section>
          ) : null}
          {mountedPages.includes("analytics-lab") ? (
            <section hidden={page !== "analytics-lab"} aria-hidden={page !== "analytics-lab"}>
              <AnalyticsLabPage />
            </section>
          ) : null}
          {mountedPages.includes("hub-network") ? (
            <section hidden={page !== "hub-network"} aria-hidden={page !== "hub-network"}>
              <HubPortalPage hubUser={portalBootstrap.hubUser} users={portalBootstrap.users} />
            </section>
          ) : null}
          {mountedPages.includes("settings") ? (
            <section hidden={page !== "settings"} aria-hidden={page !== "settings"}>
              <HubSettingsPage />
            </section>
          ) : null}
        </main>
      </div>
      <ToastViewport items={toasts} onDismiss={(id) => setToasts((current) => current.filter((item) => item.id !== id))} />
    </>
  );
}

function Sidebar({ page, onChange, collapsed, onToggle }) {
  const primarySections = [
    {
      id: "workspace",
      title: "Workspace",
      items: [{ id: "home", label: "Home", icon: "home" }],
    },
    {
      id: "document-tools",
      title: "Strumenti documentali",
      items: [
        { id: "competenze", label: "Q&A Competenze", icon: "search" },
        { id: "library", label: "Libreria documentale", icon: "folder" },
        { id: "library-qa", label: "Q&A Libreria", icon: "spark" },
        { id: "report-agent", label: "Report Agent", icon: "chart" },
      ],
    },
    {
      id: "analytics-tools",
      title: "Strumenti analitici",
      items: [{ id: "analytics-lab", label: "Analisi dati", icon: "chart" }],
    },
    {
      id: "collaboration-tools",
      title: "Collaborazione",
      items: [
        { id: "questionnaires", label: "Questionari", icon: "book" },
        { id: "hub-network", label: "Hub e utenti", icon: "book" },
      ],
    },
  ];

  const secondaryItems = [
    { id: "account", label: "Account", icon: "user" },
    { id: "settings", label: "Impostazioni", icon: "settings" },
    { id: "manual", label: "Manuale utenti", icon: "book" },
    { id: "signout", label: "Sign out", icon: "logout" },
  ];

  return (
    <aside className="sidebar">
      <div className="sidebar-top">
        <button className="sidebar-toggle" onClick={onToggle} aria-label={collapsed ? "Apri menu" : "Chiudi menu"}>
          <Icon name="menu" />
        </button>
        {!collapsed ? <div className="sidebar-brand">QA-FRT</div> : null}
      </div>

      {!collapsed ? (
        <p className="sidebar-copy">
          Workspace istituzionale per analisi competenze, libreria documentale, interrogazione RAG, generazione report e nuovi strumenti analitici/statistici.
        </p>
      ) : null}

      <nav className="sidebar-nav">
        {primarySections.map((section) => (
          <React.Fragment key={section.id}>
            {!collapsed ? <div className="sidebar-section-title">{section.title}</div> : null}
            {section.items.map((item) => (
              <button
                key={item.id}
                className={item.id === page ? "sidebar-item active" : "sidebar-item"}
                onClick={() => onChange(item.id)}
                title={collapsed ? item.label : undefined}
              >
                <Icon name={item.icon} />
                {!collapsed ? <span>{item.label}</span> : null}
              </button>
            ))}
          </React.Fragment>
        ))}
      </nav>

      <div className="sidebar-footer">
        {!collapsed ? <div className="sidebar-section-title">Utente</div> : null}
        {secondaryItems.map((item) => (
          <button
            key={item.id}
            className={item.id === page ? "sidebar-item sidebar-item-secondary active" : "sidebar-item sidebar-item-secondary"}
            type="button"
            onClick={() => {
              if (item.id === "settings") {
                onChange("settings");
              }
            }}
            title={collapsed ? item.label : undefined}
          >
            <Icon name={item.icon} />
            {!collapsed ? <span>{item.label}</span> : null}
          </button>
        ))}
      </div>
    </aside>
  );
}

function Hero({ kicker, title, subtitle, description, cardTitle, cardCopy, items }) {
  return (
    <section className="hero">
      <div className="hero-grid">
        <div>
          <span className="hero-kicker">{kicker}</span>
          <h1 dangerouslySetInnerHTML={{ __html: title }} />
          <p className="hero-subtitle">{subtitle}</p>
          <p className="hero-description">{description}</p>
        </div>
        <aside className="hero-card">
          <h3>{cardTitle}</h3>
          <p>{cardCopy}</p>
          <div className="hero-list">
            {items.map((item) => (
              <div key={item} className="hero-list-item">
                {item}
              </div>
            ))}
          </div>
        </aside>
      </div>
    </section>
  );
}

function Panel({ title, copy, children }) {
  return (
    <section className="panel">
      <div className="panel-head">
        <h2>{title}</h2>
        {copy ? <p>{copy}</p> : null}
      </div>
      {children}
    </section>
  );
}

function Icon({ name }) {
  const paths = {
    file: (
      <>
        <path d="M7.5 3.5h7l4 4v11a2 2 0 0 1-2 2h-9a2 2 0 0 1-2-2v-13a2 2 0 0 1 2-2Z" />
        <path d="M14.5 3.5v4h4" />
      </>
    ),
    eye: (
      <>
        <path d="M2.5 12s3.5-6 9.5-6 9.5 6 9.5 6-3.5 6-9.5 6-9.5-6-9.5-6Z" />
        <circle cx="12" cy="12" r="3" />
      </>
    ),
    eyeOff: (
      <>
        <path d="M3 3 21 21" />
        <path d="M10.6 6.7A10.7 10.7 0 0 1 12 6.5c6 0 9.5 5.5 9.5 5.5a17.6 17.6 0 0 1-4.2 4.5" />
        <path d="M6.4 6.8A18.4 18.4 0 0 0 2.5 12s3.5 6 9.5 6c1.4 0 2.6-.2 3.7-.6" />
        <path d="M9.9 9.9A3 3 0 0 0 14.1 14.1" />
      </>
    ),
    minus: <path d="M5 12h14" />,
    download: (
      <>
        <path d="M12 3.5v10" />
        <path d="m8.5 10.5 3.5 3.5 3.5-3.5" />
        <path d="M4 19.5h16" />
      </>
    ),
    trash: (
      <>
        <path d="M4.5 7h15" />
        <path d="M9.5 7V4.5h5V7" />
        <path d="m8 7 1 12h6l1-12" />
      </>
    ),
    spark: <path d="m12 3 1.9 4.8L19 9.7l-4.1 3 1.5 5-4.4-3-4.4 3 1.5-5-4.1-3 5.1-1.9L12 3Z" />,
    chart: (
      <>
        <path d="M4 19.5h16" />
        <path d="M7 17V9.5" />
        <path d="M12 17V5.5" />
        <path d="M17 17v-7" />
      </>
    ),
    reset: (
      <>
        <path d="M20 12a8 8 0 1 1-2.34-5.66" />
        <path d="M20 4v6h-6" />
      </>
    ),
    menu: (
      <>
        <path d="M4 7h16" />
        <path d="M4 12h16" />
        <path d="M4 17h16" />
      </>
    ),
    home: (
      <>
        <path d="m4 11 8-6 8 6" />
        <path d="M6.5 10.5v8h11v-8" />
      </>
    ),
    search: (
      <>
        <circle cx="11" cy="11" r="5.5" />
        <path d="m16 16 4 4" />
      </>
    ),
    folder: (
      <>
        <path d="M3.5 7.5h6l2 2h9v8a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2v-10a2 2 0 0 1 2-2Z" />
      </>
    ),
    user: (
      <>
        <circle cx="12" cy="8.5" r="3.5" />
        <path d="M5 19.5c1.8-3 4.1-4.5 7-4.5s5.2 1.5 7 4.5" />
      </>
    ),
    settings: (
      <>
        <circle cx="12" cy="12" r="3" />
        <path d="M19 12a7 7 0 0 0-.1-1l2-1.6-2-3.4-2.4 1a7 7 0 0 0-1.8-1l-.4-2.6h-4l-.4 2.6a7 7 0 0 0-1.8 1l-2.4-1-2 3.4L5.1 11a7 7 0 0 0 0 2l-2 1.6 2 3.4 2.4-1a7 7 0 0 0 1.8 1l.4 2.6h4l.4-2.6a7 7 0 0 0 1.8-1l2.4 1 2-3.4-2-1.6c.1-.3.1-.6.1-1Z" />
      </>
    ),
    hourglass: (
      <>
        <path d="M7 4.5h10" />
        <path d="M7 19.5h10" />
        <path d="M8 4.5c0 3 2.1 4.7 4 6 1.9-1.3 4-3 4-6" />
        <path d="M8 19.5c0-3 2.1-4.7 4-6 1.9 1.3 4 3 4 6" />
      </>
    ),
    book: (
      <>
        <path d="M5.5 4.5h11a2 2 0 0 1 2 2v12h-11a2 2 0 0 0-2 2v-14a2 2 0 0 1 2-2Z" />
        <path d="M7.5 7.5h8" />
        <path d="M7.5 11h8" />
      </>
    ),
    logout: (
      <>
        <path d="M10 4.5H6.5a2 2 0 0 0-2 2v11a2 2 0 0 0 2 2H10" />
        <path d="M13 12h7" />
        <path d="m17 8 3 4-3 4" />
      </>
    ),
    info: (
      <>
        <circle cx="12" cy="12" r="8.5" />
        <path d="M12 10v5" />
        <circle cx="12" cy="7.2" r="0.8" fill="currentColor" stroke="none" />
      </>
    ),
  };

  return (
    <svg
      className="ui-icon"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      {paths[name]}
    </svg>
  );
}

function InfoHint({ label, description }) {
  if (!description) {
    return null;
  }
  return (
    <div className="field-with-info">
      <div className="field-label-row">
        <span>{label}</span>
        <span className="info-hint-icon" title={description} aria-label={`${label}: ${description}`}>
          <Icon name="info" />
        </span>
      </div>
      <p className="field-help-text">{description}</p>
    </div>
  );
}

function HomePage({ onChange }) {
  const [homeArea, setHomeArea] = useState("documentale");
  const documentActions = [
    { title: "Q&A Competenze", copy: "Analisi su cluster, tecnologie, gap, fabbisogni e TRL basata sulla knowledge base dei questionari.", action: "Apri Q&A Competenze", target: "competenze" },
    { title: "Libreria documentale", copy: "Upload, classificazione, anteprime, download e controllo dei file esposti al RAG.", action: "Apri Libreria", target: "library" },
    { title: "Q&A Libreria", copy: "Conversazione sui documenti locali selezionati con modalità testuale, numerica o ibrida.", action: "Apri Q&A Libreria", target: "library-qa" },
    { title: "Report Agent", copy: "Scoping del report, refining della struttura e download del DOCX finale.", action: "Apri Report Agent", target: "report-agent" },
  ];
  const analyticsDataActions = [
    { title: "Analisi dati", copy: "Nuova area dedicata a upload dataset, preview tabellare e statistiche descrittive di base su file CSV/XLSX.", action: "Apri Analisi dati", target: "analytics-lab" },
  ];
  const collaborationActions = [
    { title: "Questionari", copy: "Builder Hub dei questionari, pubblicazione, anteprima utente, allegati di supporto e raccolta risposte.", action: "Apri Questionari", target: "questionnaires" },
    { title: "Hub e utenti", copy: "Area Hub con bacheca condivisa e dialogo con gli enti registrati nel portale.", action: "Apri area Hub", target: "hub-network" },
  ];

  return (
    <>
      <Hero
        kicker="Hub Rome Technopole"
        title={"QA-FRT <span>workspace</span>"}
        // subtitle="Frontend React unico per i quattro flussi operativi del progetto."
        description="L'applicazione è uno spazio riservato agli utenti dell'Hub, nel quale è possibile costruire innovazione attraverso l'uso avanzato dei dati e dell'Intelligenza Artificiale, valorizzando competenze, risultati scientifici, progettuali e dataset strutturati."
        cardCopy="Il workspace ora distingue chiaramente fra area documentale/RAG e nuova area analitica/statistica."
        items={["1. Organizza le fonti", "2. Scegli la macro-area", "3. Interroga o analizza i dati"]}
      />

      <Panel title="Aree del workspace" copy="Usa il selettore seguente per distinguere subito area documentale, area analitica e area di collaborazione dell'Hub.">
        <div className="segmented-control segmented-control-three workspace-switch" role="tablist" aria-label="Macro aree del workspace">
          <button type="button" className={homeArea === "documentale" ? "segment active" : "segment"} onClick={() => setHomeArea("documentale")}>
            Strumenti documentali
          </button>
          <button type="button" className={homeArea === "analitica" ? "segment active" : "segment"} onClick={() => setHomeArea("analitica")}>
            Strumenti analitici/statistici
          </button>
          <button type="button" className={homeArea === "collaborazione" ? "segment active" : "segment"} onClick={() => setHomeArea("collaborazione")}>
            Collaborazione / Hub
          </button>
        </div>

        {homeArea === "documentale" ? (
          <div className="workspace-area-block">
            <div className="workspace-area-head">
              <strong>Area documentale</strong>
              <p>Comprende libreria, interrogazione RAG e generazione report già disponibili nell'applicazione.</p>
            </div>
            <section className="card-grid card-grid-three">
              {documentActions.map((item) => (
                <ActionCard key={item.target} title={item.title} copy={item.copy} action={item.action} onClick={() => onChange(item.target)} />
              ))}
            </section>
          </div>
        ) : homeArea === "analitica" ? (
          <div className="workspace-area-block">
            <div className="workspace-area-head">
              <strong>Area analitica/statistica</strong>
              <p>Spazio dedicato a dataset strutturati, KPI, scoring e strumenti intelligenti di supporto alle decisioni.</p>
            </div>
            <section className="card-grid card-grid-three">
              {analyticsDataActions.map((item) => (
                <ActionCard key={item.target} title={item.title} copy={item.copy} action={item.action} onClick={() => onChange(item.target)} />
              ))}
            </section>
          </div>
        ) : (
          <div className="workspace-area-block">
            <div className="workspace-area-head">
              <strong>Collaborazione / Hub</strong>
              <p>Sezione dedicata ai flussi operativi condivisi con utenti, questionari e coordinamento Hub.</p>
            </div>
            <section className="card-grid card-grid-three">
              {collaborationActions.map((item) => (
                <ActionCard key={item.target} title={item.title} copy={item.copy} action={item.action} onClick={() => onChange(item.target)} />
              ))}
            </section>
          </div>
        )}
      </Panel>
    </>
  );
}

function HubSettingsPage() {
  const [items, setItems] = useState([]);
  const [status, setStatus] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [loadingItems, setLoadingItems] = useState(true);
  const [selectedItemId, setSelectedItemId] = useState("");
  const [selectedChunks, setSelectedChunks] = useState([]);
  const [selectedChunkCount, setSelectedChunkCount] = useState(0);
  const [chunksBusy, setChunksBusy] = useState(false);
  const previousRunningRef = useRef(false);

  async function loadIndexItems() {
    setLoadingItems(true);
    try {
      const data = await api("/api/rag-index/items");
      setItems(data.items || []);
      setStatus(data.status || null);
      const nextSelectedId =
        selectedItemId && (data.items || []).some((item) => item.item_id === selectedItemId)
          ? selectedItemId
          : (data.items || [])[0]?.item_id || "";
      setSelectedItemId(nextSelectedId);
      setError("");
    } catch (err) {
      setError(err.message || "Impossibile caricare lo stato dell'indicizzazione.");
    } finally {
      setLoadingItems(false);
    }
  }

  useEffect(() => {
    loadIndexItems();
  }, []);

  useEffect(() => {
    if (!selectedItemId) {
      setSelectedChunks([]);
      setSelectedChunkCount(0);
      return;
    }
    let cancelled = false;
    setChunksBusy(true);
    api(`/api/rag-index/chunks?item_id=${encodeURIComponent(selectedItemId)}`)
      .then((data) => {
        if (cancelled) {
          return;
        }
        setSelectedChunks(data.chunks || []);
        setSelectedChunkCount(Number(data.chunk_count || 0));
      })
      .catch(() => {
        if (cancelled) {
          return;
        }
        setSelectedChunks([]);
        setSelectedChunkCount(0);
      })
      .finally(() => {
        if (!cancelled) {
          setChunksBusy(false);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [selectedItemId]);

  useEffect(() => {
    const shouldPoll = status?.running;
    if (!shouldPoll) {
      return undefined;
    }
    const timer = window.setInterval(async () => {
      try {
        const nextStatus = await api("/api/rag-index/status");
        setStatus(nextStatus);
      } catch {
        // Ignore transient polling failures.
      }
    }, 2000);
    return () => window.clearInterval(timer);
  }, [status?.running]);

  useEffect(() => {
    const wasRunning = previousRunningRef.current;
    const isRunning = Boolean(status?.running);
    previousRunningRef.current = isRunning;
    if (!status || isRunning || !status.job_id || !wasRunning) {
      return;
    }
    loadIndexItems();
    if (status.failed_items?.length) {
      notifyApp(`Indicizzazione completata con ${status.failed_items.length} errori.`, "warning");
    } else if (status.total_items) {
      notifyApp("Indicizzazione completata.", "success");
    }
  }, [status?.running, status?.job_id]);

  async function startIndexing(itemIds = []) {
    const safeItemIds = Array.isArray(itemIds) ? itemIds.filter(Boolean) : [];
    const selectedIds = safeItemIds.length ? safeItemIds : items.map((item) => item.item_id).filter(Boolean);
    if (!selectedIds.length) {
      setError("Nessun documento disponibile per l'indicizzazione.");
      notifyApp("Nessun documento disponibile per l'indicizzazione.", "warning");
      return;
    }
    setBusy(true);
    setError("");
    setStatus((current) => ({
      ...(current || {}),
      running: true,
      active_item_id: selectedIds[0] || "",
      active_item_label: items.find((item) => item.item_id === selectedIds[0])?.name || "",
      selected_item_ids: selectedIds,
      completed_item_ids: [],
      failed_items: [],
      total_items: selectedIds.length,
      completed_count: 0,
      eta_seconds: 0,
    }));
    try {
      const nextStatus = await api("/api/rag-index/jobs", { method: "POST", json: { item_ids: safeItemIds } });
      setStatus(nextStatus);
      setError("");
      notifyApp("Indicizzazione avviata.", "success");
    } catch (err) {
      setError(err.message || "Impossibile avviare l'indicizzazione.");
      notifyApp(err.message || "Impossibile avviare l'indicizzazione.", "warning");
    } finally {
      setBusy(false);
    }
  }

  const groupedItems = useMemo(() => {
    const labels = {
      local_docs: "Corpus locale",
      hub_library: "Libreria Hub",
      portal_users: "Documenti utenti",
      questionnaire_docs: "Questionari",
    };
    return items.reduce((accumulator, item) => {
      const key = item.source_origin || "other";
      if (!accumulator[key]) {
        accumulator[key] = { label: labels[key] || "Altre fonti", items: [] };
      }
      accumulator[key].items.push(item);
      return accumulator;
    }, {});
  }, [items]);

  const running = Boolean(status?.running);
  const activeItemId = status?.active_item_id || "";
  const selectedJobItemIds = new Set(status?.selected_item_ids || []);
  const completedSet = new Set(status?.completed_item_ids || []);
  const warningSet = new Set((status?.warning_items || []).map((item) => item.item_id));
  const failedSet = new Set((status?.failed_items || []).map((item) => item.item_id));
  const selectedItem = items.find((item) => item.item_id === selectedItemId) || null;
  const jobItems = items.filter((item) => selectedJobItemIds.has(item.item_id));
  const indexedCount = items.filter((item) => Number(item.chunk_count || 0) > 0).length;
  const pendingCount = Math.max(items.length - indexedCount, 0);

  return (
    <>
      <Hero
        kicker="Impostazioni Hub"
        title={"Indicizzazione <span>documenti</span>"}
        subtitle="Controllo manuale dell'indice locale persistente per Libreria, Q&A Competenze, Q&A Libreria e Report Agent."
        description="Da qui puoi forzare l'analisi preventiva dei documenti: singolarmente o in blocco, con stato avanzamento ed ETA visibile."
        cardTitle="Come funziona"
        cardCopy="L'indicizzazione salva chunk e metadati su disco locale. Le query successive riusano l'indice e non devono ricostruire tutto da zero."
        items={["1. Scegli i documenti", "2. Avvia l'indicizzazione", "3. Monitora tempo e completamento"]}
      />

      <Panel title="Indicizzazione manuale" copy="Pagina riservata all'Hub per preparare in anticipo il corpus prima delle domande RAG.">
        <div className="index-toolbar">
          <div>
            <strong>Stato corrente</strong>
            <p className="muted-small">
              {running
                ? `In corso: ${status?.completed_count || 0}/${status?.total_items || 0} documenti completati`
                : "Nessun job in esecuzione"}
            </p>
            <p className="muted-small">
              {items.length
                ? `${indexedCount} documenti gia indicizzati | ${pendingCount} da indicizzare`
                : "Nessun documento disponibile per il monitoraggio dell'indice"}
            </p>
          </div>
          <div className="doc-actions horizontal">
            {running ? (
              <div className="index-eta-pill">
                <Icon name="hourglass" />
                <span>Tempo residuo stimato {formatDurationLabel(status?.eta_seconds || 0)}</span>
              </div>
            ) : null}
            <button type="button" className="primary-button" disabled={busy || running || !items.length} onClick={() => startIndexing(items.map((item) => item.item_id))}>
              Indicizza tutti
            </button>
          </div>
        </div>

        {error ? <p className="error-text">{error}</p> : null}
        {loadingItems ? <p className="muted-small">Caricamento documenti indicizzabili in corso...</p> : null}
        {!error && !loadingItems && !items.length ? <p className="muted-small">Nessun documento indicizzabile trovato al momento.</p> : null}

        {jobItems.length ? (
          <div className="settings-index-group">
            <div className="feed-card-head">
              <div>
                <h3>Documenti del job corrente</h3>
                <p className="muted-small">Elenco dei documenti in lavorazione o gia completati nell'ultimo job avviato.</p>
              </div>
            </div>
            <div className="settings-job-list">
              {jobItems.map((item) => {
                const isCompleted = completedSet.has(item.item_id) && Number(item.chunk_count || 0) > 0;
                const isActive = activeItemId === item.item_id;
                const isWarning = warningSet.has(item.item_id) || (completedSet.has(item.item_id) && Number(item.chunk_count || 0) <= 0);
                const isFailed = failedSet.has(item.item_id);
                return (
                  <button key={item.item_id} type="button" className={selectedItemId === item.item_id ? "job-item active" : "job-item"} onClick={() => setSelectedItemId(item.item_id)}>
                    <span className={isCompleted ? "job-item-check success" : isWarning || isFailed ? "job-item-check warning" : "job-item-check"}>
                      {isCompleted ? "✓" : isWarning || isFailed ? "!" : isActive ? "⌛" : "○"}
                    </span>
                    <span className="job-item-label">{item.name}</span>
                    <span className="job-item-meta">{item.chunk_count || 0} chunk</span>
                  </button>
                );
              })}
            </div>
          </div>
        ) : null}

        <div className="settings-index-groups">
          {Object.entries(groupedItems).map(([groupKey, group]) => (
            <section key={groupKey} className="settings-index-group">
              <div className="feed-card-head">
                <div>
                  <h3>{group.label}</h3>
                  <p className="muted-small">{group.items.length} documenti indicizzabili</p>
                </div>
              </div>

              <div className="settings-index-list">
                {group.items.map((item) => {
                  const isActive = activeItemId === item.item_id;
                  const isCompleted = completedSet.has(item.item_id) && Number(item.chunk_count || 0) > 0;
                  const isWarning = warningSet.has(item.item_id) || (completedSet.has(item.item_id) && Number(item.chunk_count || 0) <= 0);
                  const isFailed = failedSet.has(item.item_id);
                  return (
                    <article key={item.item_id} className={isActive ? "feed-card compact indexing-card active" : "feed-card compact indexing-card"}>
                      <div className="feed-card-head">
                        <div>
                          <h3>{item.name}</h3>
                          <p className="muted-small">{item.folder || item.source_origin || "Documento"}</p>
                        </div>
                        <div className="doc-actions horizontal">
                          <button type="button" className="secondary-button" disabled={busy || running} onClick={() => startIndexing([item.item_id])}>
                            Indicizza
                          </button>
                        </div>
                      </div>
                      <div className="index-card-meta">
                        <span>{Number(item.size_kb || 0).toFixed(1)} KB</span>
                        <span>{item.chunk_count || 0} chunk</span>
                        <span className={isCompleted || item.index_state === "indexed" ? "index-state success" : isWarning || item.index_state === "empty" ? "index-state warning" : "index-state pending"}>
                          {isCompleted || item.index_state === "indexed"
                            ? "Indicizzato"
                            : isWarning || item.index_state === "empty"
                              ? "Senza chunk utili"
                              : "Da indicizzare"}
                        </span>
                        {isActive ? (
                          <span className="index-eta-pill small">
                            <Icon name="hourglass" />
                            <span>{formatDurationLabel(status?.eta_seconds || 0)}</span>
                          </span>
                        ) : null}
                        {isFailed ? <span className="index-state warning">Errore</span> : null}
                      </div>
                      {item.index_note ? <p className="muted-small">{item.index_note}</p> : null}
                    </article>
                  );
                })}
              </div>
            </section>
          ))}
        </div>

        {selectedItem ? (
          <section className="settings-index-group">
            <div className="feed-card-head">
              <div>
                <h3>Chunk del documento selezionato</h3>
                <p className="muted-small">
                  {selectedItem.name} | {selectedChunkCount} chunk visibili
                </p>
              </div>
            </div>
            <div className="chunk-table-wrap">
              <table className="chunk-table">
                <thead>
                  <tr>
                    <th>Chunk</th>
                    <th>Anteprima</th>
                    <th>Metadati</th>
                  </tr>
                </thead>
                <tbody>
                  {chunksBusy ? (
                    <tr>
                      <td colSpan="3">Caricamento chunk in corso...</td>
                    </tr>
                  ) : selectedChunks.length ? (
                    selectedChunks.map((chunk) => (
                      <tr key={chunk.chunk_id}>
                        <td>{chunk.chunk_id}</td>
                        <td>{chunk.content_preview}</td>
                        <td>{Object.entries(chunk.metadata || {}).filter(([, value]) => value !== "" && value !== 0).map(([key, value]) => `${key}: ${value}`).join(" | ") || "-"}</td>
                      </tr>
                    ))
                  ) : (
                    <tr>
                      <td colSpan="3">Nessun chunk disponibile per questo documento.</td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </section>
        ) : null}
      </Panel>
    </>
  );
}

function ActionCard({ title, copy, action, onClick }) {
  return (
    <article className="action-card">
      <h3>{title}</h3>
      <p>{copy}</p>
      <button className="primary-button" onClick={onClick}>
        {action}
      </button>
    </article>
  );
}

function formatBytes(value) {
  const bytes = Math.max(Number(value) || 0, 0);
  if (bytes < 1024) {
    return `${bytes} B`;
  }
  if (bytes < 1024 * 1024) {
    return `${(bytes / 1024).toFixed(1)} KB`;
  }
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function formatDatasetValue(value) {
  if (value === null || value === undefined || value === "") {
    return "—";
  }
  if (typeof value === "number" && Number.isFinite(value)) {
    return Number.isInteger(value) ? value.toLocaleString("it-IT") : value.toLocaleString("it-IT", { maximumFractionDigits: 3 });
  }
  return String(value);
}

function formatChartValue(value, format = "number") {
  if (value === null || value === undefined || value === "") {
    return "â€”";
  }
  const numericValue = typeof value === "number" ? value : Number(value);
  if (Number.isFinite(numericValue)) {
    if (format === "currency") {
      return new Intl.NumberFormat("it-IT", { style: "currency", currency: "EUR", maximumFractionDigits: 0 }).format(numericValue);
    }
    if (format === "percent") {
      return `${numericValue.toLocaleString("it-IT", { maximumFractionDigits: 2 })}%`;
    }
    if (format === "risk_index") {
      return `${numericValue.toLocaleString("it-IT", { maximumFractionDigits: 1 })}/100`;
    }
  }
  return formatDatasetValue(value);
}

const ANALYTICS_TABLE_PAGE_OPTIONS = [25, 50, 100, 250];

function createAnalyticsFilterDrafts(definitions, current = {}) {
  const next = {};
  (definitions || []).forEach((definition) => {
    const existing = current[definition.column] || {};
    if (definition.kind === "categorical") {
      next[definition.column] = { kind: "categorical", search: existing.search || "", values: Array.isArray(existing.values) ? existing.values : [] };
    } else if (definition.kind === "numeric") {
      next[definition.column] = { kind: "numeric", min: existing.min ?? "", max: existing.max ?? "", operator: existing.operator || "", value: existing.value ?? "" };
    } else if (definition.kind === "temporal") {
      next[definition.column] = { kind: "temporal", start: existing.start || "", end: existing.end || "" };
    }
  });
  return next;
}

function buildAnalyticsFilterPayload(filterDrafts) {
  return Object.entries(filterDrafts || {})
    .map(([column, draft]) => {
      if (draft.kind === "categorical" && draft.values?.length) {
        return { column, kind: "categorical", values: draft.values };
      }
      if (draft.kind === "numeric" && (draft.min !== "" || draft.max !== "" || (draft.operator && draft.value !== ""))) {
        return { column, kind: "numeric", min: draft.min, max: draft.max, operator: draft.operator, value: draft.value };
      }
      if (draft.kind === "temporal" && (draft.start || draft.end)) {
        return { column, kind: "temporal", start: draft.start, end: draft.end };
      }
      return null;
    })
    .filter(Boolean);
}

function isoDateInputValue(value) {
  if (!value) {
    return "";
  }
  const text = String(value);
  return text.includes("T") ? text.slice(0, 10) : text;
}

function AnalyticsMetricCard({ label, value, helper }) {
  return (
    <article className="analytics-metric-card">
      <strong>{label}</strong>
      <span>{value}</span>
      {helper ? <small>{helper}</small> : null}
    </article>
  );
}

function InfoIconButton({ label, onClick }) {
  return (
    <button type="button" className="info-hint-icon analytics-info-button" aria-label={label} title={label} onClick={onClick}>
      <Icon name="info" />
    </button>
  );
}

function AnalyticsMetricCardWithInfo({ label, value, helper, explanation, onOpenInfo }) {
  return (
    <article className="analytics-metric-card">
      <div className="analytics-card-headline">
        <strong>{label}</strong>
        {explanation && onOpenInfo ? <InfoIconButton label={`Spiegazione: ${label}`} onClick={() => onOpenInfo(explanation)} /> : null}
      </div>
      <span>{value}</span>
      {helper ? <small>{helper}</small> : null}
    </article>
  );
}

function AnalyticsRolePill({ label, value }) {
  return (
    <div className="analytics-role-pill">
      <strong>{label}</strong>
      <span>{value}</span>
    </div>
  );
}

function AnalyticsInsightList({ items }) {
  return (
    <div className="analytics-insight-list">
      {(items || []).map((item, index) => (
        <article key={`${item.kind}-${index}`} className="analytics-insight-card">
          <div className="analytics-card-headline">
            <strong>{item.title}</strong>
            {item.explanation && item.onOpenInfo ? <InfoIconButton label={`Spiegazione: ${item.title}`} onClick={() => item.onOpenInfo(item.explanation)} /> : null}
          </div>
          <p>{item.message}</p>
        </article>
      ))}
    </div>
  );
}

function NarrativeInsightList({ items }) {
  if (!items?.length) {
    return null;
  }
  return (
    <div className="list-stack">
      {items.map((item, index) => (
        <article key={`story-${index}`} className="feed-card">
          <div className="feed-card-head">
            <div>
              <h3>{item.title || `Story ${index + 1}`}</h3>
              <p>{item.observation}</p>
            </div>
            <span className="token">{item.risk_or_opportunity === "risk" ? "Rischio" : "Opportunita"}</span>
          </div>
          <p><strong>Interpretazione:</strong> {item.interpretation}</p>
          {(item.supporting_evidence || []).length ? (
            <div className="history-meta-grid">
              {(item.supporting_evidence || []).map((evidence, evidenceIndex) => (
                <span key={`story-evidence-${index}-${evidenceIndex}`}>{evidence}</span>
              ))}
            </div>
          ) : null}
          {(item.impacted_entities || []).length ? (
            <p className="muted-small">Soggetti coinvolti: {(item.impacted_entities || []).join(", ")}</p>
          ) : null}
          {(item.suggested_actions || []).length ? (
            <div className="list-stack compact-list">
              {(item.suggested_actions || []).map((action, actionIndex) => (
                <div key={`story-action-${index}-${actionIndex}`} className="comment-item">
                  <strong>Azione suggerita</strong>
                  <p>{action}</p>
                </div>
              ))}
            </div>
          ) : null}
          {item.confidence ? <p className="muted-small">Confidenza: {item.confidence}</p> : null}
        </article>
      ))}
    </div>
  );
}

function AnalyticsProvenancePanel({ provenance, orchestration }) {
  if (!provenance && !(orchestration || []).length) {
    return null;
  }
  return (
    <div className="list-stack">
      {provenance ? (
        <article className="feed-card">
          <div className="feed-card-head">
            <div>
              <h3>Provenance ed evidenze</h3>
              <p>Collegamenti leggeri tra dataset, documenti correlati, filtri e attori implicati.</p>
            </div>
          </div>
          <div className="history-meta-grid">
            <span>Dataset: {provenance.dataset?.file_name || "n/d"}</span>
            <span>Righe lette: {formatDatasetValue(provenance.dataset?.row_count)}</span>
            <span>Filtri attivi: {(provenance.filters || []).length}</span>
            <span>Attori collegati: {(provenance.linked_entities || []).length}</span>
          </div>
          {(provenance.linked_documents || []).length ? (
            <div className="list-stack compact-list">
              {(provenance.linked_documents || []).map((item, index) => (
                <div key={`prov-doc-${index}`} className="comment-item">
                  <strong>{item.document_name}</strong>
                  <p>{item.excerpt}</p>
                  <small>{item.source_group} | score {formatDatasetValue(item.relevance_score)}</small>
                </div>
              ))}
            </div>
          ) : (
            <p className="muted-small">Nessun documento correlato trovato automaticamente nel repository locale.</p>
          )}
        </article>
      ) : null}
      {(orchestration || []).length ? (
        <article className="feed-card">
          <div className="feed-card-head">
            <div>
              <h3>Business orchestration layer</h3>
              <p>Suggerimenti di passo successivo non bloccanti, basati sul contesto attuale.</p>
            </div>
          </div>
          <div className="list-stack compact-list">
            {(orchestration || []).map((item, index) => (
              <div key={`orchestration-${index}`} className="comment-item">
                <strong>{item.title}</strong>
                <p>{item.message}</p>
                <small>Priorita: {item.priority || "n/d"}</small>
              </div>
            ))}
          </div>
        </article>
      ) : null}
    </div>
  );
}

function StatExplanationDrawer({ explanation, onClose }) {
  const [drawerTab, setDrawerTab] = useState("summary");

  useEffect(() => {
    setDrawerTab("summary");
  }, [explanation?.title]);

  if (!explanation) {
    return null;
  }

  const variables = explanation.variables || [];
  const thresholds = explanation.thresholds || {};
  const observations = explanation.observations || [];
  const steps = explanation.steps || [];
  const metricGuides = explanation.metric_guides || [];
  const result = explanation.result || null;

  return (
    <div className="analytics-drawer-backdrop" onClick={onClose}>
      <aside className="analytics-drawer" onClick={(event) => event.stopPropagation()}>
        <div className="analytics-drawer-head">
          <div>
            <strong>Spiegazione statistica</strong>
            <h3>{explanation.title || "Dettaglio"}</h3>
          </div>
          <button type="button" className="secondary-button" onClick={onClose}>Chiudi</button>
        </div>
        <div className="segmented-control segmented-control-two analytics-drawer-tabs">
          <button type="button" className={drawerTab === "summary" ? "segment active" : "segment"} onClick={() => setDrawerTab("summary")}>
            Sintesi
          </button>
          <button type="button" className={drawerTab === "technical" ? "segment active" : "segment"} onClick={() => setDrawerTab("technical")}>
            Dettaglio tecnico
          </button>
        </div>
        {drawerTab === "summary" ? (
          <div className="analytics-drawer-body">
            <p>{explanation.summary || "Spiegazione non disponibile."}</p>
            {result ? (
              <div className="analytics-result-banner">
                {result.score !== undefined ? <strong>Score finale: {formatDatasetValue(result.score)}/100</strong> : null}
                {result.risk_level ? <span>{result.risk_level}</span> : null}
              </div>
            ) : null}
            {steps.length ? (
              <div className="analytics-drawer-block">
                <strong>Breakdown del calcolo</strong>
                <div className="analytics-step-list">
                  {steps.map((item, index) => (
                    <div key={`step-${index}`} className="analytics-step-item">
                      <div className="analytics-step-head">
                        <span>{item.label}</span>
                        <strong>{item.delta ? `${item.delta}` : formatDatasetValue(item.value)}</strong>
                      </div>
                      <p>{item.reason}</p>
                    </div>
                  ))}
                </div>
              </div>
            ) : null}
            {observations.length ? (
              <div className="analytics-drawer-block">
                <strong>Perche lo stai vedendo</strong>
                <ul className="analytics-drawer-list">
                  {observations.map((item, index) => <li key={`obs-${index}`}>{item}</li>)}
                </ul>
              </div>
            ) : null}
          </div>
        ) : (
          <div className="analytics-drawer-body">
            <p>{explanation.technical || "Dettaglio tecnico non disponibile."}</p>
            {variables.length ? (
              <div className="analytics-drawer-block">
                <strong>Variabili usate</strong>
                <div className="analytics-token-list">
                  {variables.map((item) => <span key={item} className="token">{item}</span>)}
                </div>
              </div>
            ) : null}
            {Object.keys(thresholds).length ? (
              <div className="analytics-drawer-block">
                <strong>Soglie e regole</strong>
                <div className="analytics-threshold-list">
                  {Object.entries(thresholds).map(([key, value]) => (
                    <div key={key} className="analytics-threshold-item">
                      <span>{key}</span>
                      <strong>{formatDatasetValue(value)}</strong>
                    </div>
                  ))}
                </div>
              </div>
            ) : null}
            {metricGuides.length ? (
              <div className="analytics-drawer-block">
                <strong>Cosa significano queste metriche</strong>
                <div className="analytics-guide-list">
                  {metricGuides.map((item) => (
                    <div key={item.name} className="analytics-guide-item">
                      <strong>{item.name}</strong>
                      <p>{item.meaning}</p>
                      <small>{item.why_used}</small>
                    </div>
                  ))}
                </div>
              </div>
            ) : null}
          </div>
        )}
      </aside>
    </div>
  );
}

function AnalyticsChartCard({ chart }) {
  const points = Array.isArray(chart?.points) ? chart.points : [];
  const pointValues = points.map((item) => Number(item?.raw_value ?? item?.value)).filter((item) => Number.isFinite(item));
  const maxValue = pointValues.reduce((current, item) => Math.max(current, item), 0);
  const minValue = pointValues.reduce((current, item) => Math.min(current, item), Number.POSITIVE_INFINITY);
  const valueFormat = chart?.value_format || "number";
  const openExplanation = () => {
    if (chart?.explanation) {
      window.dispatchEvent(new CustomEvent("analytics:open-explanation", { detail: chart.explanation }));
    }
  };

  if (!chart) {
    return null;
  }

  if (chart.type === "boxplot") {
    const scale = chart.scale || {};
    const rawMin = Number(scale.min);
    const rawMax = Number(scale.max);
    const range = rawMax - rawMin || 1;
    const percent = (value) => `${Math.max(0, Math.min(100, ((Number(value) - rawMin) / range) * 100))}%`;
    const outliers = Array.isArray(chart.outliers) ? chart.outliers : [];
    const summary = chart.summary || {};

    return (
      <article className="analytics-chart-card analytics-chart-card-spotlight">
        <div className="feed-card-head">
          <div>
            <h3>{chart.title || "Distribuzione statistica"}</h3>
            <p className="muted-small">{chart.subtitle || "Distribuzione, quartili e outlier della metrica selezionata."}</p>
          </div>
          {chart.explanation ? <InfoIconButton label={`Spiegazione grafico ${chart.title || "distribuzione"}`} onClick={openExplanation} /> : null}
        </div>

        <div className="analytics-boxplot-shell" role="img" aria-label={chart.title || "Distribuzione statistica"}>
          <div className="analytics-boxplot-axis" />
          <div className="analytics-boxplot-whisker" style={{ left: percent(scale.whisker_low), width: `calc(${percent(scale.whisker_high)} - ${percent(scale.whisker_low)})` }} />
          <div className="analytics-boxplot-box" style={{ left: percent(scale.q1), width: `calc(${percent(scale.q3)} - ${percent(scale.q1)})` }} />
          <span className="analytics-boxplot-marker median" style={{ left: percent(scale.median) }} title={`Mediana: ${formatChartValue(scale.median, valueFormat)}`} />
          <span className="analytics-boxplot-marker mean" style={{ left: percent(scale.mean) }} title={`Media: ${formatChartValue(scale.mean, valueFormat)}`} />
          {outliers.map((item, index) => (
            <span
              key={`${chart.title}-outlier-${index}`}
              className="analytics-boxplot-outlier"
              style={{ left: percent(item.raw_value) }}
              title={`${item.label}: ${formatChartValue(item.raw_value, valueFormat)}`}
            />
          ))}
          <div className="analytics-boxplot-scale">
            <span>{formatChartValue(scale.min, valueFormat)}</span>
            <span>{formatChartValue(scale.q1, valueFormat)}</span>
            <span>{formatChartValue(scale.median, valueFormat)}</span>
            <span>{formatChartValue(scale.q3, valueFormat)}</span>
            <span>{formatChartValue(scale.max, valueFormat)}</span>
          </div>
        </div>

        <div className="analytics-boxplot-summary">
          <span className="token">Min: {formatChartValue(summary.min, valueFormat)}</span>
          <span className="token">Q1: {formatChartValue(summary.q1, valueFormat)}</span>
          <span className="token">Mediana: {formatChartValue(summary.median, valueFormat)}</span>
          <span className="token">Media: {formatChartValue(summary.mean, valueFormat)}</span>
          <span className="token">Q3: {formatChartValue(summary.q3, valueFormat)}</span>
          <span className="token">Max: {formatChartValue(summary.max, valueFormat)}</span>
          <span className="token">Outlier: {formatDatasetValue(summary.outlier_count)}</span>
        </div>

        {chart.caption ? <p className="muted-small analytics-chart-caption">{chart.caption}</p> : null}
      </article>
    );
  }

  if (chart.type === "trend") {
    const width = 520;
    const height = 220;
    const padding = 28;
    const safeMax = maxValue || 1;
    const safeMin = Number.isFinite(minValue) ? minValue : 0;
    const range = safeMax - safeMin || 1;
    const stepX = points.length > 1 ? (width - padding * 2) / (points.length - 1) : 0;
    const path = points
      .map((point, index) => {
        const numericValue = Number(point.raw_value ?? point.value) || 0;
        const x = padding + stepX * index;
        const y = height - padding - ((numericValue - safeMin) / range) * (height - padding * 2);
        return `${index === 0 ? "M" : "L"} ${x} ${y}`;
      })
      .join(" ");

    return (
      <article className="analytics-chart-card">
        <div className="feed-card-head">
          <div>
            <h3>{chart.title || "Trend"}</h3>
            <p className="muted-small">{chart.subtitle || `${chart.x_label || "Tempo"} vs ${chart.y_label || "Valore"}`}</p>
          </div>
          {chart.explanation ? <InfoIconButton label={`Spiegazione grafico ${chart.title || "trend"}`} onClick={openExplanation} /> : null}
        </div>
        <svg className="analytics-trend-chart" viewBox={`0 0 ${width} ${height}`} role="img" aria-label={chart.title || "Trend chart"}>
          <path d={path} fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" />
          {points.map((point, index) => {
            const numericValue = Number(point.raw_value ?? point.value) || 0;
            const x = padding + stepX * index;
            const y = height - padding - ((numericValue - safeMin) / range) * (height - padding * 2);
            return <circle key={`${chart.title}-${point.label}-${index}`} cx={x} cy={y} r="4" />;
          })}
        </svg>
        <div className="analytics-chart-legend">
          {points.map((point, index) => (
            <span key={`${chart.title}-legend-${point.label}-${index}`} title={`${point.label}: ${formatChartValue(point.raw_value ?? point.value, valueFormat)}`}>
              {point.label}: {formatChartValue(point.raw_value ?? point.value, valueFormat)}
            </span>
          ))}
        </div>
        {chart.markers ? (
          <div className="analytics-chart-markers">
            {Object.entries(chart.markers).map(([key, value]) => (
              <span key={key} className="token">{key}: {key.includes("pct") ? formatChartValue(value, "percent") : formatChartValue(value, valueFormat)}</span>
            ))}
          </div>
        ) : null}
        {chart.caption ? <p className="muted-small analytics-chart-caption">{chart.caption}</p> : null}
      </article>
    );
  }

  if (!points.length) {
    return null;
  }

  return (
    <article className="analytics-chart-card">
      <div className="feed-card-head">
        <div>
          <h3>{chart.title || "Ranking analitico"}</h3>
          <p className="muted-small">{chart.subtitle || `${chart.x_label || "Categoria"} vs ${chart.y_label || "Valore"}`}</p>
        </div>
        {chart.explanation ? <InfoIconButton label={`Spiegazione grafico ${chart.title || "ranking"}`} onClick={openExplanation} /> : null}
      </div>
      <div className="analytics-bar-chart">
        {points.map((point, index) => {
          const pointValue = Number(point.raw_value ?? point.value) || 0;
          const width = maxValue ? `${Math.max((pointValue / maxValue) * 100, 2)}%` : "0%";
          const severityClass = point.severity ? ` ${String(point.severity).replace(/\s+/g, "-")}` : "";
          return (
            <div key={`${chart.title}-${point.label}-${index}`} className="analytics-bar-row analytics-bar-row-rich">
              <div className="analytics-bar-copy">
                <span className="analytics-bar-label" title={String(point.label || "")}>{point.label || "Valore"}</span>
                {point.meta ? <small>{point.meta}</small> : null}
              </div>
              <div className="analytics-bar-track">
                <div className={`analytics-bar-fill${severityClass}`} style={{ width }} />
              </div>
              <strong>{formatChartValue(point.raw_value ?? point.value, valueFormat)}</strong>
            </div>
          );
        })}
      </div>
      {chart.caption ? <p className="muted-small analytics-chart-caption">{chart.caption}</p> : null}
    </article>
  );
}

function AnalyticsLabPage() {
  const [datasets, setDatasets] = useState([]);
  const [analyticsMode, setAnalyticsMode] = useState("upload");
  const [selectedDatasetId, setSelectedDatasetId] = useState("");
  const [datasetDetail, setDatasetDetail] = useState(null);
  const [analysisData, setAnalysisData] = useState(null);
  const [selectedFile, setSelectedFile] = useState(null);
  const [uploadBusy, setUploadBusy] = useState(false);
  const [detailBusy, setDetailBusy] = useState(false);
  const [analysisBusy, setAnalysisBusy] = useState(false);
  const [error, setError] = useState("");
  const [status, setStatus] = useState("");
  const [analyticsTab, setAnalyticsTab] = useState("profile");
  const [filterDrafts, setFilterDrafts] = useState({});
  const [appliedFilters, setAppliedFilters] = useState([]);
  const [tablePage, setTablePage] = useState(1);
  const [tablePageSize, setTablePageSize] = useState(50);
  const [tableDensity, setTableDensity] = useState("regular");
  const [columnMode, setColumnMode] = useState("balanced");
  const [activeExplanation, setActiveExplanation] = useState(null);
  const [dataQaMessages, setDataQaMessages] = useState([]);
  const [dataQaQuestion, setDataQaQuestion] = useState("");
  const [dataQaBusy, setDataQaBusy] = useState(false);
  const [dataQaSuggestions, setDataQaSuggestions] = useState([]);
  const [filtersCollapsed, setFiltersCollapsed] = useState(false);
  const [datasetsCollapsed, setDatasetsCollapsed] = useState(false);
  const [qaHistoryCollapsed, setQaHistoryCollapsed] = useState(false);

  async function loadDatasets(preferredDatasetId = "") {
    try {
      const data = await api("/api/analytics/datasets");
      const items = data.items || [];
      setDatasets(items);
      setSelectedDatasetId((current) => {
        const nextId = preferredDatasetId || current;
        return items.some((item) => item.dataset_id === nextId) ? nextId : items[0]?.dataset_id || "";
      });
      setAnalyticsMode((currentMode) => {
        if (preferredDatasetId && items.some((item) => item.dataset_id === preferredDatasetId)) {
          return "dataset";
        }
        if (currentMode === "upload") {
          return "upload";
        }
        return items.length ? "dataset" : "upload";
      });
    } catch (err) {
      setError(err.message || "Impossibile caricare i dataset analitici.");
    }
  }

  useEffect(() => {
    loadDatasets();
  }, []);

  useEffect(() => {
    if (analyticsMode !== "dataset" || !selectedDatasetId) {
      setDatasetDetail(null);
      setAnalysisData(null);
      setFilterDrafts({});
      setAppliedFilters([]);
      setActiveExplanation(null);
      setDataQaMessages([]);
      setDataQaSuggestions([]);
      return;
    }
    let cancelled = false;
    setAnalysisData(null);
    setActiveExplanation(null);
    setDataQaMessages([]);
    setDataQaSuggestions([]);
    setDataQaQuestion("");
    setAppliedFilters([]);
    setTablePage(1);
    setDetailBusy(true);
    api(`/api/analytics/datasets/${encodeURIComponent(selectedDatasetId)}`)
      .then((data) => {
        if (!cancelled) {
          const item = data.item || null;
          setError("");
          setDatasetDetail(item);
          setFilterDrafts(createAnalyticsFilterDrafts(item?.filter_definitions || []));
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setError(err.message || "Impossibile leggere il dettaglio del dataset.");
        }
      })
      .finally(() => {
        if (!cancelled) {
          setDetailBusy(false);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [selectedDatasetId, analyticsMode]);

  useEffect(() => {
    if (analyticsMode !== "dataset" || !selectedDatasetId || datasetDetail?.dataset_id !== selectedDatasetId) {
      return;
    }
    let cancelled = false;
    setAnalysisBusy(true);
    api(`/api/analytics/datasets/${encodeURIComponent(selectedDatasetId)}/analysis`, {
      method: "POST",
      json: {
        filters: appliedFilters,
        page: tablePage,
        page_size: tablePageSize,
      },
      timeout_ms: 120000,
    })
      .then((data) => {
        if (!cancelled) {
          setError("");
          setAnalysisData(data.item || null);
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setError(err.message || "Impossibile calcolare KPI e insight del dataset.");
        }
      })
      .finally(() => {
        if (!cancelled) {
          setAnalysisBusy(false);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [selectedDatasetId, analyticsMode, datasetDetail?.dataset_id, appliedFilters, tablePage, tablePageSize]);

  useEffect(() => {
    if (!analysisData || analysisData.dataset_id !== selectedDatasetId) {
      return;
    }
    setDataQaSuggestions([
      "Quali sono i record più rischiosi?",
      "Dove vedi le anomalie principali?",
      "Che trend emerge dai dati filtrati?",
      "Quale KPI sintetizza meglio il dataset corrente?",
    ]);
  }, [analysisData]);

  useEffect(() => {
    const handleOpenExplanation = (event) => {
      if (event?.detail) {
        setActiveExplanation(event.detail);
      }
    };
    window.addEventListener("analytics:open-explanation", handleOpenExplanation);
    return () => window.removeEventListener("analytics:open-explanation", handleOpenExplanation);
  }, []);

  async function uploadDataset(event) {
    event.preventDefault();
    if (!selectedFile) {
      setError("Seleziona prima un file CSV o XLSX.");
      return;
    }
    setUploadBusy(true);
    setError("");
    setStatus("");
    try {
      const formData = new FormData();
      formData.append("file", selectedFile);
      const data = await api("/api/analytics/datasets/upload", {
        method: "POST",
        body: formData,
        timeout_ms: 180000,
      });
      const nextItem = data.item || null;
      setDatasetDetail(nextItem);
      setSelectedFile(null);
      setAnalyticsMode("dataset");
      await loadDatasets(nextItem?.dataset_id || "");
      setStatus(`Dataset caricato correttamente: ${nextItem?.file_name || "dataset"}.`);
      notifyApp("Dataset analitico caricato correttamente.", "success");
    } catch (err) {
      setError(err.message || "Caricamento dataset non riuscito.");
    } finally {
      setUploadBusy(false);
      const input = document.getElementById("analytics-dataset-input");
      if (input) {
        input.value = "";
      }
    }
  }

  async function submitAnalyticsQuestion(event, presetQuestion = "") {
    if (event?.preventDefault) {
      event.preventDefault();
    }
    const question = String(presetQuestion || dataQaQuestion || "").trim();
    if (!question || !selectedDatasetId) {
      return;
    }
    const userMessage = { role: "user", content: question };
    setDataQaMessages((current) => [...current, userMessage]);
    setDataQaQuestion("");
    setDataQaBusy(true);
    try {
      const data = await api(`/api/analytics/datasets/${encodeURIComponent(selectedDatasetId)}/ask`, {
        method: "POST",
        json: {
          question,
          filters: appliedFilters,
        },
        timeout_ms: 120000,
      });
      setError("");
      setDataQaMessages((current) => [...current, { role: "assistant", content: data.answer || "Nessuna risposta disponibile." }]);
      setDataQaSuggestions(data.suggestions || []);
    } catch (err) {
      setError(err.message || "Impossibile interrogare i dati correnti.");
      setDataQaMessages((current) => [...current, { role: "assistant", content: "Non sono riuscito a rispondere alla domanda sui dati correnti." }]);
    } finally {
      setDataQaBusy(false);
    }
  }

  const selectedDatasetMeta = useMemo(
    () => datasets.find((item) => item.dataset_id === selectedDatasetId) || null,
    [datasets, selectedDatasetId],
  );
  const activeAnalysisData = analysisData?.dataset_id === selectedDatasetId ? analysisData : null;
  const roleSummary = activeAnalysisData?.role_detection || datasetDetail?.role_detection || {};
  const advancedData = activeAnalysisData?.advanced || {};
  const analyticsHistoryItems = datasets.map((item) => ({
    id: item.dataset_id,
    role: "user",
    title: item.file_name,
    content: `${formatDatasetValue(item.row_count)} righe, ${formatDatasetValue(item.column_count)} colonne`,
    meta: item.uploaded_at ? new Date(item.uploaded_at).toLocaleString("it-IT", { dateStyle: "short", timeStyle: "short" }) : "",
  }));
  const analyticsQaHistoryItems = dataQaMessages.map((item, index) => ({
    id: `qa_${index}`,
    role: item.role === "assistant" ? "assistant" : "user",
    title: item.role === "assistant" ? "Risposta" : "Domanda",
    content: item.content || "",
    meta: selectedDatasetMeta?.file_name || selectedDatasetId || "",
  }));

  return (
    <>
      <Hero
        kicker="Analisi 5"
        title={"Analisi <span>dati</span>"}
        subtitle="Nuova area separata per dataset strutturati, statistiche descrittive e preparazione del dato."
        description="Questo primo step introduce nella stessa applicazione una sezione ben distinta dagli strumenti documentali: qui si caricano file CSV/XLSX, si validano le colonne e si leggono preview e metriche di base."
        cardTitle="Roadmap area analitica"
        cardCopy="Il modulo nasce per evolvere in modo incrementale verso KPI engine, scoring rischio, benchmark e report finanziari senza toccare i flussi RAG già esistenti."
        items={["Upload dataset", "Preview tabellare", "Statistiche descrittive base"]}
      />

      <Panel title="Macro-aree del progetto" copy="La codebase mantiene distinti i flussi documentali esistenti e la nuova area analitica/statistica.">
        <div className="segmented-control segmented-control-two workspace-switch" role="tablist" aria-label="Aree applicative">
          <button type="button" className="segment" onClick={() => window.scrollTo({ top: 0, behavior: "smooth" })}>
            Strumenti documentali già attivi
          </button>
          <button type="button" className="segment active">
            Strumenti analitici/statistici
          </button>
        </div>
      </Panel>

      <div className="history-layout analytics-layout">
        <Panel title="Dataset analitici" copy="Carica un file strutturato e ottieni subito preview, validazione minima e statistiche descrittive di base.">
          <div className="segmented-control segmented-control-two analytics-mode-switch" role="tablist" aria-label="Modalita dataset analitici">
            <button
              type="button"
              className={analyticsMode === "upload" ? "segment active" : "segment"}
              onClick={() => {
                setAnalyticsMode("upload");
                setSelectedDatasetId("");
                setDatasetDetail(null);
                setAnalysisData(null);
                setSelectedFile(null);
                setError("");
                setStatus("");
              }}
            >
              Nuovo caricamento
            </button>
            <button
              type="button"
              className={analyticsMode === "dataset" ? "segment active" : "segment"}
              onClick={() => {
                setAnalyticsMode("dataset");
                if (!selectedDatasetId && datasets[0]?.dataset_id) {
                  setSelectedDatasetId(datasets[0].dataset_id);
                }
                setSelectedFile(null);
                setError("");
                setStatus("");
              }}
              disabled={!datasets.length}
            >
              Dataset esistente
            </button>
          </div>

          {analyticsMode === "upload" ? (
            <form className="stack-form" onSubmit={uploadDataset}>
              <InfoHint label="Formato dataset" description="Sono accettati file CSV, TSV, XLSX e XLS. Il caricamento non modifica i flussi documentali esistenti." />
              <input
                id="analytics-dataset-input"
                type="file"
                accept=".csv,.tsv,.xlsx,.xls"
                onChange={(event) => setSelectedFile(event.target.files?.[0] || null)}
              />
              {selectedFile ? <p className="history-meta">File selezionato: {selectedFile.name}</p> : null}
              <div className="doc-actions horizontal analytics-upload-actions">
                <button className="secondary-button icon-button" type="button" onClick={() => loadDatasets()}>
                  <Icon name="reset" />
                  <span>Aggiorna elenco</span>
                </button>
                <button className="primary-button" type="submit" disabled={uploadBusy}>
                  {uploadBusy ? "Caricamento..." : "Carica dataset"}
                </button>
              </div>
            </form>
          ) : datasets.length ? (
            <div className="stack-form analytics-inline-select">
              <label>
                <span>Dataset attivo</span>
                <select
                  value={selectedDatasetId}
                  onChange={(event) => {
                    setError("");
                    setStatus("");
                    setSelectedDatasetId(event.target.value);
                  }}
                >
                  {datasets.map((item) => (
                    <option key={item.dataset_id} value={item.dataset_id}>
                      {item.file_name}
                    </option>
                  ))}
                </select>
              </label>
            </div>
          ) : (
            <p className="muted-small">Nessun dataset disponibile. Passa a "Nuovo caricamento" per aggiungerne uno.</p>
          )}

          {status ? <p className="status-text">{status}</p> : null}
          {error ? <p className="error-text">{error}</p> : null}

          {analyticsMode === "dataset" && datasetDetail ? (
            <>
              <div className="analytics-metric-grid">
                <AnalyticsMetricCard label="Righe totali" value={formatDatasetValue(datasetDetail.row_count)} helper="Osservazioni nel dataset originale" />
                <AnalyticsMetricCard label="Righe filtrate" value={formatDatasetValue(activeAnalysisData?.filtered_row_count ?? datasetDetail.row_count)} helper="Base corrente per statistiche e KPI" />
                <AnalyticsMetricCard label="Colonne" value={formatDatasetValue(datasetDetail.column_count)} helper="Attributi rilevati nel dataset" />
                <AnalyticsMetricCard label="Dimensione file" value={formatBytes(datasetDetail.size_bytes)} helper="Peso del dataset originale" />
              </div>

              <div className="analytics-role-grid">
                <AnalyticsRolePill label="Numeriche" value={(roleSummary.numeric_columns || []).join(", ") || "Nessuna"} />
                <AnalyticsRolePill label="Categoriche" value={(roleSummary.categorical_columns || []).join(", ") || "Nessuna"} />
                <AnalyticsRolePill label="Temporali" value={(roleSummary.temporal_columns || []).join(", ") || "Nessuna"} />
              </div>

              <div className="segmented-control analytics-subtabs analytics-subtabs-three" role="tablist" aria-label="Sezioni analitiche">
                <button type="button" className={analyticsTab === "profile" ? "segment active" : "segment"} onClick={() => setAnalyticsTab("profile")}>
                  Profilo dataset
                </button>
                { /* 
                <button type="button" className={analyticsTab === "insights" ? "segment active" : "segment"} onClick={() => setAnalyticsTab("insights")}>
                Analisi KPI / Insight
               </button>  
               */
               }           
                <button type="button" className={analyticsTab === "advanced" ? "segment active" : "segment"} onClick={() => setAnalyticsTab("advanced")}>
                  Scoring & Analisi avanzata
                </button>
                <button type="button" className={analyticsTab === "qa" ? "segment active" : "segment"} onClick={() => setAnalyticsTab("qa")}>
                  Q&A Dati
                </button>
              </div>

              {analyticsTab === "profile" ? (
                <>
              <div className="preview-table-shell">
                <div className="feed-card-head">
                  <div>
                    <h3>Preview dataset e tabella filtrata</h3>
                    <p className="muted-small">
                      Contenitore scrollabile orizzontalmente e verticalmente. Con dataset grandi la tabella e paginata lato server per non bloccare la UI.
                    </p>
                  </div>
                </div>
                <div className="analytics-toolbar">
                  <label>
                    <span>Densita</span>
                    <select value={tableDensity} onChange={(event) => setTableDensity(event.target.value)}>
                      <option value="compact">Compatta</option>
                      <option value="regular">Standard</option>
                      <option value="wide">Ampia</option>
                    </select>
                  </label>
                  <label>
                    <span>Larghezza colonne</span>
                    <select value={columnMode} onChange={(event) => setColumnMode(event.target.value)}>
                      <option value="compact">Compatta</option>
                      <option value="balanced">Bilanciata</option>
                      <option value="wide">Estesa</option>
                    </select>
                  </label>
                  <label>
                    <span>Righe per pagina</span>
                    <select value={tablePageSize} onChange={(event) => { setTablePageSize(Number(event.target.value)); setTablePage(1); }}>
                      {ANALYTICS_TABLE_PAGE_OPTIONS.map((option) => <option key={option} value={option}>{option}</option>)}
                    </select>
                  </label>
                </div>
                {activeAnalysisData?.empty_result ? <p className="error-text">I filtri correnti non restituiscono risultati. Modifica o azzera i filtri per continuare l'analisi.</p> : null}
                <div className={`analytics-table-shell ${tableDensity}`}>
                  <div className="analytics-table-scroll">
                    <table className="preview-table analytics-data-table">
                      <thead>
                        <tr>
                          {(activeAnalysisData?.table?.columns || []).map((column) => {
                            const widthMultiplier = columnMode === "compact" ? 0.8 : columnMode === "wide" ? 1.25 : 1;
                            return <th key={column.name} style={{ minWidth: `${Math.round((column.width_hint || 140) * widthMultiplier)}px` }} title={column.name}>{column.name}</th>;
                          })}
                        </tr>
                      </thead>
                      <tbody>
                        {(activeAnalysisData?.table?.rows || []).map((row, rowIndex) => (
                          <tr key={`preview-${rowIndex}`}>
                            {(activeAnalysisData?.table?.columns || []).map((column) => {
                              const widthMultiplier = columnMode === "compact" ? 0.8 : columnMode === "wide" ? 1.25 : 1;
                              return (
                                <td key={`${rowIndex}-${column.name}`} style={{ minWidth: `${Math.round((column.width_hint || 140) * widthMultiplier)}px` }} title={formatDatasetValue(row[column.name])}>
                                  <span className="analytics-cell-value">{formatDatasetValue(row[column.name])}</span>
                                </td>
                              );
                            })}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
                <div className="analytics-table-footer">
                  <p className="muted-small">
                    {analysisBusy
                      ? "Aggiornamento tabella filtrata in corso..."
                      : `Righe ${formatDatasetValue(activeAnalysisData?.table?.start_row || 0)}-${formatDatasetValue(activeAnalysisData?.table?.end_row || 0)} di ${formatDatasetValue(activeAnalysisData?.table?.total_rows || 0)}.`}
                  </p>
                  <div className="doc-actions horizontal">
                    <button className="secondary-button" type="button" disabled={!activeAnalysisData?.table?.has_previous || analysisBusy} onClick={() => setTablePage((current) => Math.max(current - 1, 1))}>Pagina precedente</button>
                    <button className="secondary-button" type="button" disabled={!activeAnalysisData?.table?.has_next || analysisBusy} onClick={() => setTablePage((current) => current + 1)}>Pagina successiva</button>
                  </div>
                </div>
              </div>

              <div className="preview-table-shell">
                <div className="feed-card-head">
                  <div>
                    <h3>Profilo colonne</h3>
                    <p className="muted-small">Tipi rilevati, valori nulli, cardinalità e sample stabili. Il sample mostra i primi valori distinti non nulli nell'ordine di apparizione, quindi non è casuale.</p>
                  </div>
                </div>
                <table className="preview-table">
                  <thead>
                    <tr>
                      <th>Colonna</th>
                      <th>Tipo</th>
                      <th>Ruolo</th>
                      <th>Null</th>
                      <th>Non null</th>
                      <th>Valori unici</th>
                      <th>Sample</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(activeAnalysisData?.columns || datasetDetail.columns || []).map((column) => (
                      <tr key={column.name}>
                        <td>{column.name}</td>
                        <td>{column.dtype}</td>
                        <td>{column.kind}</td>
                        <td>{formatDatasetValue(column.null_count)}</td>
                        <td>{formatDatasetValue(column.non_null_count)}</td>
                        <td>{formatDatasetValue(column.unique_count)}</td>
                        <td title={column.sample_description || ""}>{(column.sample_values || []).map((item) => formatDatasetValue(item)).join(" | ") || "?"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              <div className="preview-table-shell">
                <div className="feed-card-head">
                  <div>
                    <h3>Statistiche descrittive numeriche</h3>
                    <p className="muted-small">Count, media, dispersione e quartili ricalcolati sul dataset filtrato corrente.</p>
                  </div>
                </div>
                {activeAnalysisData?.numeric_statistics?.length ? (
                  <table className="preview-table">
                    <thead>
                      <tr>
                        <th>Colonna</th>
                        <th>Count</th>
                        <th>Mean</th>
                        <th>Std</th>
                        <th>Min</th>
                        <th>Q1</th>
                        <th>Mediana</th>
                        <th>Q3</th>
                        <th>Max</th>
                      </tr>
                    </thead>
                    <tbody>
                      {activeAnalysisData.numeric_statistics.map((item) => (
                        <tr key={item.column}>
                          <td>{item.column}</td>
                          <td>{formatDatasetValue(item.count)}</td>
                          <td>{formatDatasetValue(item.mean)}</td>
                          <td>{formatDatasetValue(item.std)}</td>
                          <td>{formatDatasetValue(item.min)}</td>
                          <td>{formatDatasetValue(item.q1)}</td>
                          <td>{formatDatasetValue(item.median)}</td>
                          <td>{formatDatasetValue(item.q3)}</td>
                          <td>{formatDatasetValue(item.max)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                ) : (
                  <p className="muted-small">Nessuna colonna numerica disponibile per il calcolo delle statistiche descrittive nel sottoinsieme corrente.</p>
                )}
              </div>
                </>
              ) : analyticsTab === "insights" ? (
                <Panel title="Analisi KPI / Insight" copy="Lettura guidata del dataset: insight automatici, ranking e KPI di primo livello sul sottoinsieme filtrato.">
                  {analysisBusy && !activeAnalysisData ? <p className="muted-small">Analisi del dataset in corso: sto caricando KPI, insight e grafici.</p> : null}
                  {!analysisBusy && !activeAnalysisData && error ? <p className="error-text">I KPI non sono disponibili perché la richiesta di analisi non è andata a buon fine: {error}</p> : null}
                  <div className="analytics-kpi-grid">
                    <AnalyticsMetricCardWithInfo label="Osservazioni analizzate" value={formatDatasetValue(activeAnalysisData?.kpis?.overview?.observation_count)} helper="Base del motore KPI sul filtro corrente" explanation={activeAnalysisData?.kpis?.overview?.explanation} onOpenInfo={setActiveExplanation} />
                    <AnalyticsMetricCard label="Categorie top" value={formatDatasetValue(activeAnalysisData?.kpis?.overview?.top_categories?.length || 0)} helper="Distribuzioni categoriche sintetizzate" />
                    <AnalyticsMetricCard label="Insight automatici" value={formatDatasetValue((activeAnalysisData?.insights || []).length)} helper="Messaggi sintetici basati sui dati reali" />
                    <AnalyticsMetricCard label="Grafici pronti" value={formatDatasetValue((activeAnalysisData?.charts || []).length)} helper="Payload disponibili per le prossime evoluzioni visuali" />
                  </div>
                  <AnalyticsInsightList items={(activeAnalysisData?.insights || []).map((item) => ({ ...item, onOpenInfo: setActiveExplanation }))} />
                  <NarrativeInsightList items={activeAnalysisData?.storytelling || []} />
                  <AnalyticsProvenancePanel provenance={activeAnalysisData?.provenance} orchestration={activeAnalysisData?.orchestration || []} />
                  {(activeAnalysisData?.kpis?.business?.ranking || []).length ? (
                    <div className="preview-table-shell">
                      <div className="feed-card-head">
                        <div>
                          <h3>Ranking e concentrazione</h3>
                          <p className="muted-small">KPI interpretativi calcolati con logica euristica su colonne temporali, categoriche e numeriche.</p>
                        </div>
                      </div>
                      <table className="preview-table">
                        <thead>
                          <tr>
                            <th>Rank</th>
                            <th>Categoria</th>
                            <th>Valore</th>
                            <th>Share %</th>
                          </tr>
                        </thead>
                        <tbody>
                          {(activeAnalysisData?.kpis?.business?.ranking || []).map((item) => (
                            <tr key={`${item.category}-${item.rank}`}>
                              <td>
                                <div className="analytics-inline-info">
                                  <span>{item.rank}</span>
                                  {item.explanation ? <InfoIconButton label={`Spiegazione ranking ${item.category}`} onClick={() => setActiveExplanation(item.explanation)} /> : null}
                                </div>
                              </td>
                              <td>{item.category}</td>
                              <td>{formatDatasetValue(item.value)}</td>
                              <td>{formatDatasetValue(item.share_pct)}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  ) : null}
                  {(activeAnalysisData?.charts || []).length ? (
                    <div className="analytics-chart-grid">
                      {(activeAnalysisData?.charts || []).map((chart) => (
                        <AnalyticsChartCard key={chart.title} chart={chart} />
                      ))}
                    </div>
                  ) : null}
                </Panel>
              ) : analyticsTab === "advanced" ? (
                <Panel title="Scoring & Analisi avanzata" copy="Supporto decisionale interpretabile: scoring regolare, anomalie, segmenti comparabili e prime previsioni lineari.">
                  {analysisBusy && !activeAnalysisData ? <p className="muted-small">Scoring e analisi avanzata in caricamento sul dataset corrente.</p> : null}
                  {!analysisBusy && !activeAnalysisData && error ? <p className="error-text">Lo scoring non è disponibile perché la richiesta di analisi non è andata a buon fine: {error}</p> : null}
                  <div className="analytics-kpi-grid">
                    <AnalyticsMetricCardWithInfo
                      label="Score medio"
                      value={formatDatasetValue(advancedData?.scoring?.summary?.average_score)}
                      helper="Media degli score 0-100 nel sottoinsieme corrente"
                      explanation={{
                        title: "Score medio del campione",
                        summary: `Lo score medio del campione è ${formatDatasetValue(advancedData?.scoring?.summary?.average_score)} su 100.`,
                        technical: "La media aggrega gli score record-level calcolati con regole trasparenti basate su z-score, soglie IQR e anomalie multiple.",
                        variables: ["score"],
                        thresholds: { low_risk_min: 70, medium_risk_min: 40 },
                        observations: advancedData?.scoring?.rules || [],
                      }}
                      onOpenInfo={setActiveExplanation}
                    />
                    <AnalyticsMetricCard label="Alto rischio" value={formatDatasetValue(advancedData?.scoring?.summary?.high_risk_count)} helper="Record con score sotto 40" />
                    <AnalyticsMetricCardWithInfo
                      label="Record anomali"
                      value={formatDatasetValue(advancedData?.anomalies?.summary?.flagged_record_count)}
                      helper="Record con almeno una anomalia rilevata"
                      explanation={{
                        title: "Record anomali",
                        summary: `${formatDatasetValue(advancedData?.anomalies?.summary?.flagged_record_count)} record mostrano segnali fuori distribuzione.`,
                        technical: "Un record anomalo è segnalato quando una o più colonne superano le soglie z-score o IQR.",
                        variables: ["z-score", "IQR"],
                        thresholds: { zscore_limit: 3 },
                        observations: [`Totale flag: ${formatDatasetValue(advancedData?.anomalies?.summary?.total_flags)}`],
                      }}
                      onOpenInfo={setActiveExplanation}
                    />
                    <AnalyticsMetricCardWithInfo
                      label="Previsioni light"
                      value={formatDatasetValue((advancedData?.forecasts?.items || []).length)}
                      helper="Trend lineare disponibile quando esiste una dimensione temporale"
                      explanation={(advancedData?.forecasts?.items || [])[0]?.explanation}
                      onOpenInfo={setActiveExplanation}
                    />
                  </div>

                  <div className="preview-table-shell">
                    <div className="feed-card-head">
                      <div>
                        <h3>Risk & performance scoring</h3>
                        <p className="muted-small">Score interpretabile 0-100 con classi di rischio e motivazioni esplicite.</p>
                      </div>
                    </div>
                    {(advancedData?.scoring?.records || []).length ? (
                      <table className="preview-table">
                        <thead>
                          <tr>
                            <th>Entità</th>
                            <th>Score</th>
                            <th>Classe</th>
                            <th>Motivi principali</th>
                          </tr>
                        </thead>
                        <tbody>
                          {(advancedData?.scoring?.records || []).map((item) => (
                            <tr key={`score-${item.row_id}`}>
                              <td>{item.entity_label}</td>
                              <td>
                                <div className="analytics-inline-info">
                                  <strong>{formatDatasetValue(item.score)}</strong>
                                  {item.explanation ? <InfoIconButton label={`Spiegazione score ${item.entity_label}`} onClick={() => setActiveExplanation(item.explanation)} /> : null}
                                </div>
                              </td>
                              <td><span className={`analytics-risk-pill ${String(item.risk_level || "").replace(/\s+/g, "-")}`}>{item.risk_level}</span></td>
                              <td>{(item.reasons || []).join(" ")}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    ) : (
                      <p className="muted-small">Non ci sono abbastanza colonne numeriche per calcolare uno score interpretabile sul dataset corrente.</p>
                    )}
                  </div>

                  <div className="analytics-advanced-grid">
                    <div className="preview-table-shell">
                      <div className="feed-card-head">
                        <div>
                          <h3>Anomalie rilevate</h3>
                          <p className="muted-small">Outlier su z-score e IQR, con indicazione delle colonne coinvolte.</p>
                        </div>
                      </div>
                      {(advancedData?.anomalies?.columns || []).length ? (
                        <table className="preview-table">
                          <thead>
                            <tr>
                              <th>Colonna</th>
                              <th>Record flaggati</th>
                              <th>z-score</th>
                              <th>IQR</th>
                            </tr>
                          </thead>
                          <tbody>
                            {(advancedData?.anomalies?.columns || []).map((item) => (
                              <tr key={`anomaly-${item.column}`}>
                                <td>
                                  <div className="analytics-inline-info">
                                    <span>{item.column}</span>
                                    {item.explanation ? <InfoIconButton label={`Spiegazione anomalia ${item.column}`} onClick={() => setActiveExplanation(item.explanation)} /> : null}
                                  </div>
                                </td>
                                <td>{formatDatasetValue(item.flagged_count)}</td>
                                <td>{formatDatasetValue(item.zscore_count)}</td>
                                <td>{formatDatasetValue(item.iqr_count)}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      ) : (
                        <p className="muted-small">Nessuna anomalia forte rilevata sul sottoinsieme corrente.</p>
                      )}
                    </div>

                    <div className="preview-table-shell">
                      <div className="feed-card-head">
                        <div>
                          <h3>Segmenti e confronti</h3>
                          <p className="muted-small">Segmentazione leggera basata sui quantili del principale indicatore numerico.</p>
                        </div>
                      </div>
                      {(advancedData?.segmentation?.segments || []).length ? (
                        <div className="analytics-insight-list">
                          {(advancedData?.segmentation?.segments || []).map((item) => (
                            <article key={`segment-${item.segment}`} className="analytics-insight-card">
                              <div className="analytics-card-headline">
                                <strong>{item.segment}</strong>
                                {item.explanation ? <InfoIconButton label={`Spiegazione segmento ${item.segment}`} onClick={() => setActiveExplanation(item.explanation)} /> : null}
                              </div>
                              <p>{item.description}</p>
                              <small>{formatDatasetValue(item.size)} record | media {formatDatasetValue(item.mean_value)}</small>
                            </article>
                          ))}
                        </div>
                      ) : (
                        <p className="muted-small">Segmentazione non disponibile: servono più dati numerici utili nel campione corrente.</p>
                      )}
                      {(advancedData?.segmentation?.comparisons || []).length ? (
                        <div className="analytics-comparison-list">
                          {(advancedData?.segmentation?.comparisons || []).map((comparison) => (
                            <div key={comparison.title} className="analytics-comparison-card">
                              <strong>{comparison.title}</strong>
                              <div className="analytics-token-list">
                                {(comparison.rows || []).map((row) => (
                                  <span key={`${comparison.title}-${row.group}`} className="token">
                                    {row.group}: media {formatDatasetValue(row.mean)} su {row.metric_column}
                                  </span>
                                ))}
                              </div>
                            </div>
                          ))}
                        </div>
                      ) : null}
                    </div>
                  </div>

                  <div className="preview-table-shell">
                    <div className="feed-card-head">
                      <div>
                        <h3>Prime previsioni leggere</h3>
                        <p className="muted-small">Trend e stima lineare del periodo successivo quando il dataset ha una dimensione temporale affidabile.</p>
                      </div>
                    </div>
                    {(advancedData?.forecasts?.items || []).length ? (
                      <div className="analytics-forecast-list">
                        {(advancedData?.forecasts?.items || []).map((item) => (
                          <article key={`forecast-${item.metric_column}`} className="analytics-insight-card">
                            <div className="analytics-card-headline">
                              <strong>{item.metric_column}</strong>
                              {item.explanation ? <InfoIconButton label={`Spiegazione previsione ${item.metric_column}`} onClick={() => setActiveExplanation(item.explanation)} /> : null}
                            </div>
                            <p>
                              Trend <strong>{item.direction}</strong> nel periodo {formatDatasetValue(item.history_window?.start)} - {formatDatasetValue(item.history_window?.end)}.
                              Ultimo valore {formatDatasetValue(item.last_observation?.value)}, stima successiva {formatDatasetValue(item.next_estimate?.value)}, affidabilità <strong>{item.reliability}</strong>.
                            </p>
                          </article>
                        ))}
                      </div>
                    ) : (
                      <p className="muted-small">Previsione non disponibile: {advancedData?.forecasts?.unavailable_reason || "servono almeno una colonna temporale e una metrica numerica con sufficiente storico."}</p>
                    )}
                  </div>
                </Panel>
              ) : (
                <Panel title="Q&A Dati" copy="Interroga il dataset corrente usando solo il contesto attivo: dataset selezionato, filtri applicati, KPI, insight e segnali avanzati.">
                  <div className="analytics-qa-shell">
                    <div className="analytics-qa-suggestions">
                      {(dataQaSuggestions || []).map((item) => (
                        <button key={item} type="button" className="filter-pill" onClick={() => submitAnalyticsQuestion(null, item)} disabled={dataQaBusy}>
                          {item}
                        </button>
                      ))}
                    </div>
                    <ChatLog messages={dataQaMessages} busy={dataQaBusy} exportSource="Q&A Dati" />
                    <form className="chat-form" onSubmit={submitAnalyticsQuestion}>
                      <textarea value={dataQaQuestion} onChange={(event) => setDataQaQuestion(event.target.value)} placeholder="Chiedi, ad esempio: quali sono i record più rischiosi? Dove vedi le anomalie principali? Che trend emerge dai dati filtrati?" rows={3} />
                      <button className="primary-button" type="submit" disabled={dataQaBusy || !selectedDatasetId}>
                        {dataQaBusy ? "Analisi in corso..." : "Interroga i dati"}
                      </button>
                    </form>
                  </div>
                </Panel>
              )}
            </>
          ) : analyticsMode === "dataset" && detailBusy ? (
            <p className="muted-small">Caricamento dettaglio dataset in corso...</p>
          ) : (
            <div className="chat-log chat-log-empty">
              <div className="chat-empty-state">
                <strong>{analyticsMode === "upload" ? "Nuovo caricamento attivo" : "Nessun dataset selezionato"}</strong>
                <p>{analyticsMode === "upload" ? "Seleziona un file CSV/XLSX e caricalo per iniziare una nuova analisi." : "Scegli un dataset gi? presente nello storico laterale o dal menu a tendina."}</p>
              </div>
            </div>
          )}
        </Panel>

        <aside className="analytics-side-column">
          <section className={`history-rail analytics-rail-card analytics-filter-sidebar ${filtersCollapsed ? "rail-collapsed" : ""}`}>
            <div className="history-rail-head analytics-rail-head-with-toggle">
              <div>
                <h3>Filtri analitici</h3>
                <p>Restano sempre visibili mentre scorri preview, profilo colonne e statistiche.</p>
              </div>
              <button type="button" className="history-item-action" onClick={() => setFiltersCollapsed((current) => !current)} aria-label={filtersCollapsed ? "Espandi filtri" : "Comprimi filtri"} title={filtersCollapsed ? "Espandi filtri" : "Comprimi filtri"}>
                <Icon name={filtersCollapsed ? "menu" : "minus"} />
              </button>
            </div>
            {!filtersCollapsed ? (
              analyticsMode === "dataset" && datasetDetail ? (
                <>
                  <div className="analytics-filter-stack">
                    {(datasetDetail.filter_definitions || []).length ? (
                      (datasetDetail.filter_definitions || []).map((definition) => {
                        const draft = filterDrafts?.[definition.column] || {};
                        if (definition.kind === "categorical") {
                          return (
                            <article key={definition.column} className="analytics-filter-card analytics-filter-card-compact">
                              <strong>{definition.column}</strong>
                              <small>Scegli un valore oppure lascia "Tutti".</small>
                              <label className="analytics-filter-field">
                                <span>Valore</span>
                                <select
                                  value={(draft.values || [])[0] || ""}
                                  onChange={(event) =>
                                    setFilterDrafts((current) => ({
                                      ...current,
                                      [definition.column]: { ...draft, values: event.target.value ? [event.target.value] : [] },
                                    }))
                                  }
                                >
                                  <option value="">Tutti</option>
                                  {(definition.options || []).map((option) => (
                                    <option key={`${definition.column}-${option.value}`} value={option.value}>
                                      {option.value} ({formatDatasetValue(option.count)})
                                    </option>
                                  ))}
                                </select>
                              </label>
                            </article>
                          );
                        }
                        if (definition.kind === "numeric") {
                          return (
                            <article key={definition.column} className="analytics-filter-card analytics-filter-card-compact">
                              <strong>{definition.column}</strong>
                              <small>Intervallo numerico e confronto opzionale.</small>
                              <div className="analytics-inline-fields analytics-inline-fields-compact">
                                <label><span>Da</span><input type="number" value={draft.min ?? ""} onChange={(event) => setFilterDrafts((current) => ({ ...current, [definition.column]: { ...draft, min: event.target.value } }))} /></label>
                                <label><span>A</span><input type="number" value={draft.max ?? ""} onChange={(event) => setFilterDrafts((current) => ({ ...current, [definition.column]: { ...draft, max: event.target.value } }))} /></label>
                              </div>
                              <div className="analytics-inline-fields analytics-inline-fields-compact">
                                <label>
                                  <span>Op.</span>
                                  <select value={draft.operator || ""} onChange={(event) => setFilterDrafts((current) => ({ ...current, [definition.column]: { ...draft, operator: event.target.value } }))}>
                                    <option value="">Nessuno</option>
                                    <option value=">">&gt;</option>
                                    <option value=">=">&gt;=</option>
                                    <option value="<">&lt;</option>
                                    <option value="<=">&lt;=</option>
                                  </select>
                                </label>
                                <label><span>Valore</span><input type="number" value={draft.value ?? ""} onChange={(event) => setFilterDrafts((current) => ({ ...current, [definition.column]: { ...draft, value: event.target.value } }))} /></label>
                              </div>
                            </article>
                          );
                        }
                        return (
                          <article key={definition.column} className="analytics-filter-card analytics-filter-card-compact">
                            <strong>{definition.column}</strong>
                            <small>Intervallo data applicato alla vista corrente.</small>
                            <div className="analytics-inline-fields analytics-inline-fields-compact">
                              <label><span>Da</span><input type="date" value={draft.start || ""} min={isoDateInputValue(definition.min)} max={isoDateInputValue(definition.max)} onChange={(event) => setFilterDrafts((current) => ({ ...current, [definition.column]: { ...draft, start: event.target.value } }))} /></label>
                              <label><span>A</span><input type="date" value={draft.end || ""} min={isoDateInputValue(definition.min)} max={isoDateInputValue(definition.max)} onChange={(event) => setFilterDrafts((current) => ({ ...current, [definition.column]: { ...draft, end: event.target.value } }))} /></label>
                            </div>
                          </article>
                        );
                      })
                    ) : (
                      <p className="muted-small">Questo dataset non espone filtri configurabili.</p>
                    )}
                  </div>
                  <div className="doc-actions analytics-filter-actions analytics-filter-actions-stacked">
                    <button
                      type="button"
                      className="secondary-button"
                      onClick={() => {
                        setFilterDrafts(createAnalyticsFilterDrafts(datasetDetail.filter_definitions || []));
                        setAppliedFilters([]);
                        setTablePage(1);
                      }}
                    >
                      Reset filtri
                    </button>
                    <button type="button" className="primary-button" disabled={analysisBusy} onClick={() => { setTablePage(1); setAppliedFilters(buildAnalyticsFilterPayload(filterDrafts)); }}>
                      {analysisBusy ? "Aggiornamento..." : "Applica filtri"}
                    </button>
                  </div>
                  {activeAnalysisData?.active_filters?.length ? (
                    <div className="analytics-active-filters">
                      {activeAnalysisData.active_filters.map((item, index) => (
                        <span key={`${item.column}-${index}`} className="filter-pill active">{item.column}: {item.label}</span>
                      ))}
                    </div>
                  ) : (
                    <p className="muted-small">Nessun filtro attivo: statistiche e KPI si riferiscono all'intero dataset.</p>
                  )}
                </>
              ) : (
                <p className="muted-small">
                  {analyticsMode === "upload"
                    ? "I filtri si attivano quando selezioni un dataset esistente dalla colonna destra."
                    : "Seleziona un dataset per abilitare i filtri e ricalcolare statistiche e KPI."}
                </p>
              )
            ) : (
              <p className="muted-small">Sezione compressa. Espandi per vedere e applicare i filtri.</p>
            )}
          </section>

          <section className={`analytics-rail-shell ${datasetsCollapsed ? "rail-shell-collapsed" : ""}`}>
            <div className="history-rail analytics-rail-card">
              <div className="history-rail-head analytics-rail-head-with-toggle">
                <div>
                  <h3>Dataset attivi</h3>
                  <p>Storico locale dei dataset disponibili nell'area analitica.</p>
                </div>
                <button type="button" className="history-item-action" onClick={() => setDatasetsCollapsed((current) => !current)} aria-label={datasetsCollapsed ? "Espandi dataset attivi" : "Comprimi dataset attivi"} title={datasetsCollapsed ? "Espandi dataset attivi" : "Comprimi dataset attivi"}>
                  <Icon name={datasetsCollapsed ? "menu" : "minus"} />
                </button>
              </div>
              {!datasetsCollapsed ? (
                <ConversationHistoryRail
                  className="analytics-rail-card-inner"
                  title=""
                  subtitle=""
                  items={analyticsHistoryItems}
                  selectedId={analyticsMode === "dataset" ? selectedDatasetId : ""}
                  onSelect={(id) => {
                    setError("");
                    setStatus("");
                    setAnalyticsMode("dataset");
                    setSelectedDatasetId(id);
                  }}
                  emptyCopy="Nessun dataset caricato nell'area analitica."
                />
              ) : (
                <p className="muted-small">Sezione compressa. Espandi per navigare i dataset caricati.</p>
              )}
            </div>
          </section>

          <section className={`analytics-rail-shell ${qaHistoryCollapsed ? "rail-shell-collapsed" : ""}`}>
            <div className="history-rail analytics-rail-card">
              <div className="history-rail-head analytics-rail-head-with-toggle">
                <div>
                  <h3>Storico domande</h3>
                  <p>Domande e risposte del Q&A dati per il dataset corrente.</p>
                </div>
                <button type="button" className="history-item-action" onClick={() => setQaHistoryCollapsed((current) => !current)} aria-label={qaHistoryCollapsed ? "Espandi storico domande" : "Comprimi storico domande"} title={qaHistoryCollapsed ? "Espandi storico domande" : "Comprimi storico domande"}>
                  <Icon name={qaHistoryCollapsed ? "menu" : "minus"} />
                </button>
              </div>
              {!qaHistoryCollapsed ? (
                <ConversationHistoryRail
                  className="analytics-rail-card-inner"
                  title=""
                  subtitle=""
                  items={analyticsQaHistoryItems}
                  emptyCopy="Nessuna domanda posta finora nel Q&A dati."
                />
              ) : (
                <p className="muted-small">Sezione compressa. Espandi per vedere lo storico delle domande.</p>
              )}
            </div>
          </section>
        </aside>
      </div>
      <StatExplanationDrawer explanation={activeExplanation} onClose={() => setActiveExplanation(null)} />
    </>
  );
}

function CompetenzePage() {
  const [clusters, setClusters] = useState([]);
  const [selectedCluster, setSelectedCluster] = useState("");
  const [descriptions, setDescriptions] = useState([]);
  const [clusterFieldLabel, setClusterFieldLabel] = useState("Cluster tecnologico");
  const [clusterFieldHelper, setClusterFieldHelper] = useState("");
  const [detailsTitle, setDetailsTitle] = useState("Tecnologie associate");
  const [libraryFiles, setLibraryFiles] = useState([]);
  const [messages, setMessages] = useState([]);
  const [collapsedMessageIds, setCollapsedMessageIds] = useState([]);
  const [hiddenMessageIds, setHiddenMessageIds] = useState([]);
  const [question, setQuestion] = useState("");
  const [documentScope, setDocumentScope] = useState("local_docs");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [status, setStatus] = useState("");
  const [busySince, setBusySince] = useState(0);
  const [estimatedSeconds, setEstimatedSeconds] = useState(estimateCompetenzeSeconds({}));

  useEffect(() => {
    api(`/api/competenze/source-clusters?document_scope=${encodeURIComponent(documentScope)}`)
      .then((data) => {
        const items = data.items || [];
        setClusters(items);
        setClusterFieldLabel(data.label || "Cluster o tema");
        setClusterFieldHelper(data.helper || "");
        setDetailsTitle(data.summary_title || "Dettagli associati");
        setSelectedCluster((current) => (items.includes(current) ? current : items[0] || ""));
      })
      .catch((err) => setError(err.message));
  }, [documentScope]);

  useEffect(() => {
    if (!selectedCluster) {
      setDescriptions([]);
      return;
    }
    api(`/api/competenze/source-clusters/details?document_scope=${encodeURIComponent(documentScope)}&cluster_label=${encodeURIComponent(selectedCluster)}`)
      .then((data) => {
        setDescriptions(data.items || []);
        if (data.summary_title) {
          setDetailsTitle(data.summary_title);
        }
      })
      .catch((err) => setError(err.message));
  }, [documentScope, selectedCluster]);

  useEffect(() => {
    api("/api/library/files")
      .then((data) => setLibraryFiles(data.items || []))
      .catch((err) => setError(err.message));
  }, []);

  const techSummary = useMemo(
    () => descriptions.map((item) => item.technology).filter(Boolean).join(" | "),
    [descriptions],
  );

  const activeCompetenzeDocs = useMemo(
    () => libraryFiles.filter((item) => item.enabled_for_competenze_rag),
    [libraryFiles],
  );

  const competenzeScopeOptions = useMemo(() => {
    const options = [
      { value: "local_docs", label: "DB questionario 2025", helper: "Usa il corpus locale e la tassonomia competenze nativa QA-FRT." },
    ];
    activeCompetenzeDocs.forEach((item) => {
      const sourceLabel = isPortalDocument(item)
        ? "Utente"
        : isQuestionnaireDocument(item)
          ? "Questionario"
          : "Hub";
      const ownerLabel = item.owner_name || item.owner_organization || sourceLabel;
      options.push({
        value: `doc::${item.relative_path}`,
        label: `${item.name} | ${ownerLabel}`,
        helper: `Documento ${sourceLabel.toLowerCase()} selezionato per l'analisi competenze.`,
      });
    });
    return options;
  }, [activeCompetenzeDocs]);

  useEffect(() => {
    if (competenzeScopeOptions.some((item) => item.value === documentScope)) {
      return;
    }
    setDocumentScope("local_docs");
  }, [competenzeScopeOptions, documentScope]);

  const selectedScopeMeta = useMemo(
    () => competenzeScopeOptions.find((item) => item.value === documentScope) || competenzeScopeOptions[0] || null,
    [competenzeScopeOptions, documentScope],
  );

  const clusterScopeNote = useMemo(() => {
    if (!selectedScopeMeta) {
      return "La selezione analitica dipende dalla fonte dati corrente.";
    }
    if (documentScope === "local_docs") {
      return "Il cluster usa la tassonomia locale QA-FRT (dati del questionario)";
    }
    return clusterFieldHelper || "La selezione viene letta direttamente dal semantic layer del documento scelto.";
  }, [clusterFieldHelper, documentScope, selectedScopeMeta]);

  async function submitQuestion(event) {
    event.preventDefault();
    const text = question.trim();
    if (!text || !selectedCluster) {
      return;
    }
    setQuestion("");
    setBusy(true);
    setError("");
    const eta = estimateCompetenzeSeconds({ guided: false, documentScope });
    const startedAt = Date.now();
    setEstimatedSeconds(eta);
    setBusySince(startedAt);
    setStatus(buildRagProgressMessage({ area: "Q&A Competenze", elapsedSeconds: 0, estimatedSeconds: eta }));
    const scopeLabel = selectedScopeMeta?.label || "DB questionario 2025";
    const scopedPrompt = `[Domanda libera] Cluster: ${selectedCluster} | Fonte: ${scopeLabel}\n${text}`;
    setMessages((current) => [...current, { role: "user", content: scopedPrompt }]);
    try {
      const data = await api("/api/competenze/ask", {
        method: "POST",
        timeout_ms: 180000,
        json: { question: text, cluster: selectedCluster, document_scope: documentScope },
      });
      setMessages((current) => [...current, { role: "assistant", content: data.answer }]);
      setStatus(
        data?.meta?.fallback_used
          ? "Q&A Competenze: risposta completata con fallback locale dopo un timeout del modello."
          : `Q&A Competenze: risposta pronta in ${Math.max(1, Math.round((Date.now() - startedAt) / 1000))} sec.`,
      );
    } catch (err) {
      setError(err.message);
      setStatus("");
    } finally {
      setBusy(false);
      setBusySince(0);
    }
  }

  function messageIdFor(message, index) {
    return `${message.role}-${index}-${String(message.content || "").slice(0, 80)}`;
  }

  function toggleCollapsedMessage(messageId) {
    setCollapsedMessageIds((current) => (
      current.includes(messageId) ? current.filter((item) => item !== messageId) : [...current, messageId]
    ));
  }

  function toggleHiddenMessage(messageId) {
    setHiddenMessageIds((current) => (
      current.includes(messageId) ? current.filter((item) => item !== messageId) : [...current, messageId]
    ));
  }

  useEffect(() => {
    if (!busy || !busySince) {
      return;
    }
    const update = () => {
      const elapsedSeconds = Math.max(1, Math.round((Date.now() - busySince) / 1000));
      setStatus(buildRagProgressMessage({ area: "Q&A Competenze", elapsedSeconds, estimatedSeconds }));
    };
    update();
    const timer = window.setInterval(update, 1000);
    return () => window.clearInterval(timer);
  }, [busy, busySince, estimatedSeconds]);

  async function runGuided(action) {
    if (!selectedCluster) {
      setError("Seleziona prima un cluster tecnologico.");
      return;
    }
    setBusy(true);
    setError("");
    const eta = estimateCompetenzeSeconds({ guided: true, documentScope });
    const startedAt = Date.now();
    setEstimatedSeconds(eta);
    setBusySince(startedAt);
    setStatus(buildRagProgressMessage({ area: "Q&A Competenze", elapsedSeconds: 0, estimatedSeconds: eta }));
    const prompt = `[${action.label}] Cluster: ${selectedCluster}`;
    setMessages((current) => [...current, { role: "user", content: prompt }]);
    try {
      const data = await api("/api/competenze/guided", {
        method: "POST",
        timeout_ms: 180000,
        json: { cluster: selectedCluster, objective_key: action.key, document_scope: documentScope },
      });
      setMessages((current) => [...current, { role: "assistant", content: data.answer }]);
      setStatus(
        data?.meta?.fallback_used
          ? "Q&A Competenze: risposta completata con fallback locale dopo un timeout del modello."
          : `Q&A Competenze: risposta pronta in ${Math.max(1, Math.round((Date.now() - startedAt) / 1000))} sec.`,
      );
    } catch (err) {
      setError(err.message);
      setStatus("");
    } finally {
      setBusy(false);
      setBusySince(0);
    }
  }

  return (
    <>
      <Hero kicker="Analisi 1" title={"Q&amp;A <span>Competenze</span>"} subtitle="Console analitica su cluster, tecnologie e priorita del progetto." description="La pagina permette di analizzare i risultati di ricerca, le competenze associate, estratte dai files caricati in libreria." cardTitle="Pipeline analitica" cardCopy="Prima scegli il cluster, poi lanci un approfondimento guidato oppure una domanda libera." items={["Selezione cluster", "Azioni guidate", "Risposta conversazionale"]} />

      <Panel title="Analisi guidata" copy="Scegli prima la fonte dati, poi il cluster e infine avvia un'analisi guidata o una domanda libera.">
        {error ? <p className="error-text">{error}</p> : null}
        <section className="prompt-section prompt-section-tight">
          <div className="prompt-section-head">
            <h3>Fonte dati</h3>
            <p>{selectedScopeMeta?.helper || "Usa il corpus locale e i documenti attivati per Competenze."}</p>
          </div>
          <label className="field-inline">
            <span>Seleziona fonte</span>
            <select value={documentScope} onChange={(event) => setDocumentScope(event.target.value)}>
              {competenzeScopeOptions.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
          </label>
          <p className="muted-small">
            {activeCompetenzeDocs.length
              ? `${activeCompetenzeDocs.length} documenti sono disponibili nel dropdown per RAG Competenze.`
              : "Nessun documento esterno attivo: l'analisi usera solo DB questionario 2025 finche non abiliti documenti nella Libreria."}
          </p>
        </section>

        <div className="competence-layout">
          <div className="field-block">
            <label>{clusterFieldLabel}</label>
            <select value={selectedCluster} onChange={(event) => setSelectedCluster(event.target.value)}>
              {clusters.map((cluster) => (
                <option key={cluster} value={cluster}>
                  {cluster}
                </option>
              ))}
            </select>
            <p className="muted-small">{clusterScopeNote}</p>
          </div>

          <div className="info-box competence-tech-box">
            <h3>{detailsTitle}</h3>
            <p>{techSummary || "Nessuna descrizione disponibile per il cluster selezionato."}</p>
            <div className="competence-tech-list">
              {descriptions.slice(0, 4).map((item, index) => (
                <p key={`${item.technology}-${index}`} className="muted-small">
                  {item.description}
                </p>
              ))}
            </div>
          </div>
        </div>

        <section className="prompt-section">
          <div className="prompt-section-head">
            <h3>Azioni guidate</h3>
            <p>Scorciatoie operative per avviare analisi ricorrenti senza formulare ogni volta il prompt manualmente.</p>
          </div>
          <div className="button-grid compact-button-grid">
            {GUIDED_ACTIONS.map((action) => (
              <button key={action.key} className="primary-button" onClick={() => runGuided(action)} disabled={busy}>
                {action.label}
              </button>
            ))}
          </div>
        </section>
      </Panel>

      <Panel title="Conversazione" copy="Storico locale della sessione React con risposta restituita dal backend Python.">
        {(messages.some((message) => message.role === "assistant") || hiddenMessageIds.length) ? (
          <div className="chat-toolbar">
            <span className="history-meta">
              {hiddenMessageIds.length
                ? `${hiddenMessageIds.length} risposte nascoste in questa sessione.`
                : "Puoi ridurre o nascondere le risposte dell'assistente."}
            </span>
            <div className="chat-toolbar-actions">
              {messages.some((message) => message.role === "assistant") ? (
                <button
                  className="secondary-button icon-button"
                  type="button"
                  onClick={() => {
                    const assistantIds = messages
                      .map((message, index) => ({ message, index }))
                      .filter((item) => item.message.role === "assistant")
                      .map((item) => messageIdFor(item.message, item.index));
                    setHiddenMessageIds(assistantIds);
                  }}
                >
                  <Icon name="eyeOff" />
                  <span>Nascondi risposte</span>
                </button>
              ) : null}
              {hiddenMessageIds.length ? (
                <button className="secondary-button" type="button" onClick={() => setHiddenMessageIds([])}>
                  Mostra tutte
                </button>
              ) : null}
            </div>
          </div>
        ) : null}
        <ChatLog
          messages={messages}
          busy={busy}
          hiddenMessageIds={hiddenMessageIds}
          collapsedMessageIds={collapsedMessageIds}
          messageIdResolver={messageIdFor}
          exportSource="Q&A Competenze"
        />
        <form className="chat-form" onSubmit={submitQuestion}>
          <textarea value={question} onChange={(event) => setQuestion(event.target.value)} placeholder="Chiedi su competenze, gap, fabbisogni, tecnologie, TRL..." rows={3} />
          <button className="primary-button" type="submit" disabled={busy}>
            {busy ? "Analisi..." : "Invia"}
          </button>
        </form>
        {status ? <p className="status-text">{status}</p> : null}
      </Panel>
    </>
  );
}

function LibraryPage({ onChange }) {
  const [files, setFiles] = useState([]);
  const [uploads, setUploads] = useState([]);
  const [uploadMode, setUploadMode] = useState("textual");
  const [searchTerm, setSearchTerm] = useState("");
  const [sourceFilter, setSourceFilter] = useState("hub");
  const [portalKindFilter, setPortalKindFilter] = useState("all");
  const [extFilter, setExtFilter] = useState([]);
  const [sortDesc, setSortDesc] = useState(false);
  const [preview, setPreview] = useState("");
  const [previewTitle, setPreviewTitle] = useState("");
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");
  const previewRef = useRef(null);
  const [semanticBusy, setSemanticBusy] = useState(false);
  const [semanticModalItem, setSemanticModalItem] = useState(null);
  const [semanticModalProfile, setSemanticModalProfile] = useState("competenze");
  const [semanticSuggestions, setSemanticSuggestions] = useState({ source_kind: "document", sheets: [], columns: {}, preview_columns: [] });
  const [semanticForm, setSemanticForm] = useState({
    source_kind: "document",
    primary_topic: "",
    secondary_topics: "",
    selected_sheet: "",
    grouping_column: "",
    item_column: "",
    entity_column: "",
    detail_column: "",
    notes: "",
  });

  async function loadLibrary() {
    try {
      const fileData = await api("/api/library/files");
      const nextFiles = fileData.items || [];
      setFiles(nextFiles);
      const allExts = [...new Set(nextFiles.map((item) => (item.extension || "").replace(".", "")).filter(Boolean))];
      setExtFilter((current) => (current.length ? current.filter((item) => allExts.includes(item)) : allExts));
    } catch (err) {
      setError(err.message);
    }
  }

  useEffect(() => {
    loadLibrary();
  }, []);

  function setLibraryFlag(relativePaths, key, value) {
    const selected = new Set((Array.isArray(relativePaths) ? relativePaths : [relativePaths]).filter(Boolean));
    setFiles((current) => current.map((item) => (
      selected.has(item.relative_path) ? { ...item, [key]: value } : item
    )));
  }

  const availableExtensions = useMemo(
    () => [...new Set(files.map((item) => (item.extension || "").replace(".", "")).filter(Boolean))].sort(),
    [files],
  );

  const visibleFiles = useMemo(() => {
    const allowedExts = new Set(extFilter.map((item) => `.${item.toLowerCase()}`));
    const result = files.filter((item) => {
      const haystack = [item.name, item.relative_path, item.analysis_mode_label, item.extension].filter(Boolean).join(" ").toLowerCase();
      if (searchTerm.trim() && !haystack.includes(searchTerm.trim().toLowerCase())) {
        return false;
      }
      if (sourceFilter === "hub" && (isPortalDocument(item) || isQuestionnaireDocument(item))) {
        return false;
      }
      if (sourceFilter === "portal" && !isPortalDocument(item)) {
        return false;
      }
      if (sourceFilter === "questionnaire" && !isQuestionnaireDocument(item)) {
        return false;
      }
      if (sourceFilter === "portal" && portalKindFilter === "single" && item.bundle_key) {
        return false;
      }
      if (sourceFilter === "portal" && portalKindFilter === "bundle" && !item.bundle_key) {
        return false;
      }
      if (allowedExts.size && !allowedExts.has((item.extension || "").toLowerCase())) {
        return false;
      }
      return true;
    });
    result.sort((a, b) => {
      const left = `${a.name || ""} ${(a.extension || "")}`.toLowerCase();
      const right = `${b.name || ""} ${(b.extension || "")}`.toLowerCase();
      if (left < right) {
        return sortDesc ? 1 : -1;
      }
      if (left > right) {
        return sortDesc ? -1 : 1;
      }
      return 0;
    });
    return result;
  }, [extFilter, files, portalKindFilter, searchTerm, sortDesc, sourceFilter]);

  const ragDocs = visibleFiles.filter((item) => item.enabled_for_rag);
  const visibleBundleGroups = useMemo(() => {
    const grouped = new Map();
    visibleFiles.filter((item) => isPortalDocument(item) && item.bundle_key).forEach((item) => {
      const current = grouped.get(item.bundle_key) || {
        bundle_key: item.bundle_key,
        bundle_name: item.bundle_name || "Fascicolo",
        owner_name: item.owner_name || "",
        owner_organization: item.owner_organization || "",
        visibility: item.visibility,
        items: [],
        total_size_kb: 0,
      };
      current.items.push(item);
      current.total_size_kb += Number(item.size_kb || 0);
      grouped.set(item.bundle_key, current);
    });
    return Array.from(grouped.values()).sort((left, right) => left.bundle_name.localeCompare(right.bundle_name));
  }, [visibleFiles]);
  const visibleSinglePortalFiles = useMemo(
    () => visibleFiles.filter((item) => !(isPortalDocument(item) && item.bundle_key)),
    [visibleFiles],
  );

  const currentSemanticColumns = useMemo(() => {
    if (!semanticSuggestions.columns || typeof semanticSuggestions.columns !== "object") {
      return [];
    }
    const activeSheet = semanticForm.selected_sheet || semanticSuggestions.sheets?.[0] || "";
    return semanticSuggestions.columns[activeSheet] || semanticSuggestions.preview_columns || [];
  }, [semanticForm.selected_sheet, semanticSuggestions]);

  useEffect(() => {
    if (semanticForm.source_kind === "document") {
      setSemanticForm((current) => ({
        ...current,
        selected_sheet: "",
        grouping_column: "",
        item_column: "",
        entity_column: "",
        detail_column: "",
      }));
      return;
    }
    if ((semanticForm.source_kind === "tabular" || semanticForm.source_kind === "mixed") && semanticSuggestions.sheets?.length) {
      setSemanticForm((current) => ({
        ...current,
        selected_sheet: current.selected_sheet || semanticSuggestions.sheets[0] || "",
      }));
    }
  }, [semanticForm.source_kind, semanticSuggestions.sheets]);

  async function uploadFiles(event) {
    event.preventDefault();
    if (!uploads.length) {
      setError("Seleziona almeno un file.");
      return;
    }
    const uploadedCount = uploads.length;
    const data = new FormData();
    data.append("folder", "/");
    data.append("analysis_mode", uploadMode);
    uploads.forEach((file) => data.append("files", file));
    setError("");
    setStatus("");
    try {
      await fetch("/api/library/upload", { method: "POST", body: data }).then(async (response) => {
        if (!response.ok) {
          const payload = await response.json().catch(() => ({}));
          throw new Error(payload.detail || "Upload non riuscito");
        }
      });
      setUploads([]);
      setStatus(`Upload completato in modalita ${DOC_ANALYSIS_MODES.find((item) => item.value === uploadMode)?.label || uploadMode}.`);
      notifyApp(
        uploadedCount === 1
          ? "Documento caricato correttamente."
          : `${uploadedCount} documenti caricati correttamente.`,
        "success",
      );
      await loadLibrary();
      notifyLibraryCatalogChanged();
    } catch (err) {
      setError(err.message);
    }
  }

  async function toggleBundleRag(bundle, value) {
    setError("");
    const bundlePaths = (bundle.items || []).map((item) => item.relative_path);
    setLibraryFlag(bundlePaths, "enabled_for_rag", value);
    try {
      await Promise.all(
        (bundle.items || []).map((item) =>
          api("/api/library/file/rag", {
            method: "POST",
            json: { relative_path: item.relative_path, enabled: value },
          }),
        ),
      );
      notifyApp(`RAG fascicolo ${value ? "attivato" : "disattivato"} correttamente`);
      await loadLibrary();
      notifyLibraryCatalogChanged();
    } catch (err) {
      setLibraryFlag(bundlePaths, "enabled_for_rag", !value);
      setError(err.message);
    }
  }

  async function openSemanticConfig(item, profile = "competenze", enableAfterSave = false) {
    setSemanticBusy(true);
    setError("");
    try {
      const data = await api(`/api/library/file/semantic-config/suggestions?relative_path=${encodeURIComponent(item.relative_path)}&profile=${encodeURIComponent(profile)}`);
      const suggestions = data.item || { source_kind: "document", sheets: [], columns: {}, preview_columns: [] };
      const config =
        profile === "library"
          ? item.semantic_config_library || data.config || {}
          : item.semantic_config_competenze || item.semantic_config || data.config || {};
      setSemanticSuggestions(suggestions);
      setSemanticModalProfile(profile);
      setSemanticModalItem({ ...item, enableAfterSave });
      setSemanticForm({
        source_kind: config.source_kind || suggestions.source_kind || (item.extension === ".xlsx" ? "tabular" : "document"),
        primary_topic: config.primary_topic || "",
        secondary_topics: (config.secondary_topics || []).join(", "),
        selected_sheet: config.selected_sheet || suggestions.sheets?.[0] || "",
        grouping_column: config.grouping_column || "",
        item_column: config.item_column || "",
        entity_column: config.entity_column || "",
        detail_column: config.detail_column || "",
        notes: config.notes || "",
      });
    } catch (err) {
      setError(err.message);
    } finally {
      setSemanticBusy(false);
    }
  }

  function closeSemanticModal() {
    setSemanticModalItem(null);
  }

  async function saveSemanticConfig() {
    if (!semanticModalItem) {
      return;
    }
    const modalItem = semanticModalItem;
    const modalProfile = semanticModalProfile;
    const validationError = validateSemanticConfig(semanticForm, semanticModalProfile);
    if (validationError) {
      setError(validationError);
      return;
    }
    setSemanticBusy(true);
    setError("");
    try {
      await api("/api/library/file/semantic-config", {
        method: "POST",
        json: {
          source_key: modalItem.relative_path,
          profile: modalProfile,
          source_kind: semanticForm.source_kind,
          primary_topic: semanticForm.primary_topic.trim(),
          secondary_topics: parseSemanticTopics(semanticForm.secondary_topics),
          selected_sheet: semanticForm.selected_sheet,
          grouping_column: semanticForm.grouping_column,
          item_column: semanticForm.item_column,
          entity_column: semanticForm.entity_column,
          detail_column: semanticForm.detail_column,
          notes: semanticForm.notes.trim(),
        },
      });
      closeSemanticModal();
      if (modalItem.enableAfterSave) {
        const endpoint = modalProfile === "library" ? "/api/library/file/rag" : "/api/library/file/competenze-rag";
        notifyApp(`Semantic layer ${SEMANTIC_PROFILE_META[modalProfile].label} salvato. Attivazione in corso...`, "success");
        await api(endpoint, { method: "POST", json: { relative_path: modalItem.relative_path, enabled: true } });
        notifyApp(`${SEMANTIC_PROFILE_META[modalProfile].label} attivato correttamente`, "success");
      } else {
        notifyApp(`Semantic layer ${SEMANTIC_PROFILE_META[modalProfile].label} aggiornato`, "success");
      }
      await loadLibrary();
    } catch (err) {
      setError(err.message);
    } finally {
      setSemanticBusy(false);
    }
  }

  async function toggleCompetenzeRag(item, value) {
    setError("");
    setLibraryFlag(item.relative_path, "enabled_for_competenze_rag", value);
    try {
      await api("/api/library/file/competenze-rag", { method: "POST", json: { relative_path: item.relative_path, enabled: value } });
      notifyApp(`Q&A Competenze ${value ? "attivato" : "disattivato"} correttamente`);
      await loadLibrary();
      notifyLibraryCatalogChanged();
    } catch (err) {
      setLibraryFlag(item.relative_path, "enabled_for_competenze_rag", !value);
      setError(err.message);
    }
  }

  async function toggleRag(itemOrPath, value) {
    setError("");
    const path = typeof itemOrPath === "string" ? itemOrPath : itemOrPath.relative_path;
    setLibraryFlag(path, "enabled_for_rag", value);
    try {
      await api("/api/library/file/rag", { method: "POST", json: { relative_path: path, enabled: value } });
      notifyApp(`RAG ${value ? "attivato" : "disattivato"} correttamente`);
      await loadLibrary();
      notifyLibraryCatalogChanged();
    } catch (err) {
      setLibraryFlag(path, "enabled_for_rag", !value);
      setError(err.message);
    }
  }

  async function toggleBundleCompetenzeRag(bundle, value) {
    setError("");
    const bundlePaths = (bundle.items || []).map((item) => item.relative_path);
    setLibraryFlag(bundlePaths, "enabled_for_competenze_rag", value);
    try {
      await Promise.all(
        (bundle.items || []).map((item) =>
          api("/api/library/file/competenze-rag", {
            method: "POST",
            json: { relative_path: item.relative_path, enabled: value },
          }),
        ),
      );
      notifyApp(`Q&A Competenze fascicolo ${value ? "attivato" : "disattivato"} correttamente`);
      await loadLibrary();
      notifyLibraryCatalogChanged();
    } catch (err) {
      setLibraryFlag(bundlePaths, "enabled_for_competenze_rag", !value);
      setError(err.message);
    }
  }

  async function updateAnalysisMode(path, value) {
    setError("");
    try {
      await api("/api/library/file/mode", { method: "POST", json: { relative_path: path, analysis_mode: value } });
      notifyApp("Categoria analitica aggiornata");
      await loadLibrary();
      notifyLibraryCatalogChanged();
    } catch (err) {
      setError(err.message);
    }
  }

  async function showPreview(path) {
    try {
      const data = await api(`/api/library/file/preview?relative_path=${encodeURIComponent(path)}`);
      const currentItem = files.find((item) => item.relative_path === path);
      setPreviewTitle(currentItem?.name || path);
      setPreview(data.preview || "Anteprima non disponibile.");
      setStatus("Anteprima caricata.");
      window.setTimeout(() => {
        previewRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
      }, 0);
    } catch (err) {
      setError(err.message);
      notifyApp(err.message || "Anteprima non disponibile.", "warning");
    }
  }

  async function removeFile(path) {
    setError("");
    setStatus("");
    try {
      await fetch(`/api/library/file?relative_path=${encodeURIComponent(path)}`, { method: "DELETE" }).then(async (response) => {
        if (!response.ok) {
          const payload = await response.json().catch(() => ({}));
          throw new Error(payload.detail || "Eliminazione fallita");
        }
      });
      setStatus(`Eliminato: ${path}`);
      notifyApp("Documento eliminato correttamente");
      await loadLibrary();
      notifyLibraryCatalogChanged();
    } catch (err) {
      setError(err.message);
    }
  }

  function renderLibraryCard(item) {
    return (
      <article key={item.relative_path} className="doc-card doc-card-library">
        <div className="doc-main compact doc-main-library">
          <div className="doc-icon-badge doc-icon-badge-compact">
            <Icon name="file" />
            <span>{(item.extension || item.file_family || "file").replace(".", "").toUpperCase()}</span>
          </div>
          <div className="doc-copy">
            <h3>{item.name}</h3>
            <p>
              {(item.extension || "").replace(".", "").toUpperCase()} | {item.size_kb} KB | {item.analysis_mode_label || "Testuale"}
              {isPortalDocument(item) ? ` | Utente: ${item.owner_name || "N/A"}` : ""}
            </p>
            {item.bundle_name ? <p className="muted-small">Fascicolo: {item.bundle_name}</p> : null}
            {isPortalDocument(item) ? <p className="muted-small">Origine: {item.owner_organization || item.owner_name || "Utente"} | {item.bundle_key ? "Elemento di fascicolo" : "Documento singolo"}</p> : null}
            {isQuestionnaireDocument(item) ? <p className="muted-small">Questionario: {item.owner_organization || "Questionario"} | Compilatore: {item.owner_name || "Utente"}</p> : null}
            <code>{item.relative_path}</code>
          </div>
        </div>

        <div className="doc-toolbar doc-toolbar-library">
          <div className="doc-control-grid">
            <label className="field-inline">
              <span>Categoria</span>
              <select className="compact-select" value={item.analysis_mode || "textual"} onChange={(event) => updateAnalysisMode(item.relative_path, event.target.value)} disabled={Boolean(item.read_only)}>
                {DOC_ANALYSIS_MODES.map((mode) => (
                  <option key={mode.value} value={mode.value}>{mode.label}</option>
                ))}
              </select>
            </label>
            <div className="layer-toggle-stack">
              <div className="layer-toggle-row">
                <button
                  type="button"
                  className={item.enabled_for_rag ? "rag-toggle active rag-toggle-compact rag-toggle-library" : "rag-toggle rag-toggle-compact rag-toggle-library"}
                  title={isPortalDocument(item) ? "L'Hub puo decidere se includere questo contenuto utenti nel Q&A Libreria, ma non puo modificarlo o eliminarlo" : item.enabled_for_rag ? "Attivo per l'interrogazione documentale della Libreria" : "Escluso dal Q&A Libreria"}
                  onClick={() => toggleRag(item, !item.enabled_for_rag)}
                >
                  <span className="switch-ui" />
                  <span className="rag-copy">
                    <strong>Q&amp;A Libreria</strong>
                  </span>
                </button>
                {/* Configuratore semantic layer temporaneamente disattivato. */}
              </div>
              <div className="layer-toggle-row">
                <button
                  type="button"
                  className={item.enabled_for_competenze_rag ? "rag-toggle active rag-toggle-compact rag-toggle-library" : "rag-toggle rag-toggle-compact rag-toggle-library"}
                  title="Includi questo documento nel perimetro documentale del Q&A Competenze."
                  onClick={() => toggleCompetenzeRag(item, !item.enabled_for_competenze_rag)}
                >
                  <span className="switch-ui" />
                  <span className="rag-copy">
                    <strong>Q&amp;A Competenze</strong>
                  </span>
                </button>
                {/* Configuratore semantic layer temporaneamente disattivato. */}
              </div>
            </div>
          </div>

          <div className="doc-actions horizontal doc-actions-library">
            <button className="secondary-button icon-button" type="button" onClick={() => showPreview(item.relative_path)}>
              <Icon name="eye" />
              <span>Anteprima</span>
            </button>
            <a className="secondary-button icon-button" href={`/api/library/file/download?relative_path=${encodeURIComponent(item.relative_path)}`}>
              <Icon name="download" />
              <span>Download</span>
            </a>
            <button className="secondary-button icon-button danger" type="button" onClick={() => removeFile(item.relative_path)} disabled={Boolean(item.read_only)} title={item.read_only ? `Documento caricato da utente ${item.owner_name || "N/A"}` : undefined}>
              <Icon name="trash" />
              <span>{item.read_only ? "Bloccato" : "Elimina"}</span>
            </button>
          </div>
        </div>
      </article>
    );
  }

  function renderPortalBundleCard(bundle) {
    const bundleRagEnabled = (bundle.items || []).every((item) => Boolean(item.enabled_for_rag));
    const bundleCompetenzeEnabled = (bundle.items || []).every((item) => Boolean(item.enabled_for_competenze_rag));
    return (
      <article key={bundle.bundle_key} className="doc-card bundle-card">
        <div className="bundle-header">
          <div className="doc-main compact bundle-summary-main">
            <div className="doc-icon-badge doc-icon-badge-compact">
              <Icon name="file" />
              <span>ZIP</span>
            </div>
            <div className="doc-copy bundle-summary-copy">
              <h3>{bundle.bundle_name}</h3>
              <p>{bundle.items.length} file</p>
            </div>
          </div>
        </div>
        <div className="bundle-files-list">
          {bundle.items.map((item) => (
            <article key={item.relative_path} className="bundle-file-row">
              <div className="bundle-file-copy">
                <strong>{item.name}</strong>
                <p className="muted-small">{(item.extension || item.file_family || "file").replace(".", "").toUpperCase()} | {item.size_kb} KB | {item.analysis_mode_label || "Testuale"}</p>
              </div>
              <div className="bundle-file-actions">
                <div className="layer-toggle-stack bundle-toggle-stack">
                  <div className="layer-toggle-row">
                    <button
                      type="button"
                      className={item.enabled_for_rag ? "rag-toggle active rag-toggle-compact rag-toggle-library" : "rag-toggle rag-toggle-compact rag-toggle-library"}
                      title="Includi o escludi questo singolo file dal Q&A Libreria."
                      onClick={() => toggleRag(item, !item.enabled_for_rag)}
                    >
                      <span className="switch-ui" />
                      <span className="rag-copy">
                        <strong>Q&amp;A Libreria</strong>
                      </span>
                    </button>
                    {/* Configuratore semantic layer temporaneamente disattivato. */}
                  </div>
                  <div className="layer-toggle-row">
                    <button
                      type="button"
                      className={item.enabled_for_competenze_rag ? "rag-toggle active rag-toggle-compact rag-toggle-library" : "rag-toggle rag-toggle-compact rag-toggle-library"}
                      title="Includi o escludi questo singolo file dal Q&A Competenze."
                      onClick={() => toggleCompetenzeRag(item, !item.enabled_for_competenze_rag)}
                    >
                      <span className="switch-ui" />
                      <span className="rag-copy">
                        <strong>Q&amp;A Competenze</strong>
                      </span>
                    </button>
                    {/* Configuratore semantic layer temporaneamente disattivato. */}
                  </div>
                </div>
                <div className="doc-actions horizontal bundle-action-row">
                  <button className="secondary-button icon-button" type="button" onClick={() => showPreview(item.relative_path)}>
                    <Icon name="eye" />
                    <span>Anteprima</span>
                  </button>
                  <a className="secondary-button icon-button" href={`/api/library/file/download?relative_path=${encodeURIComponent(item.relative_path)}`}>
                    <Icon name="download" />
                    <span>Download</span>
                  </a>
                </div>
              </div>
            </article>
          ))}
          <div className="bundle-meta-footer">
            <div className="bundle-meta-copy">
              <p><strong>Peso totale:</strong> {bundle.total_size_kb.toFixed(1)} KB</p>
              <p><strong>Utente:</strong> {bundle.owner_name || "N/A"}</p>
              <p><strong>Ente:</strong> {bundle.owner_organization || bundle.owner_name || "Utente"}</p>
              <p><strong>Tipo:</strong> Fascicolo multi-file</p>
            </div>
            <div className="bundle-meta-actions">
              <div className="doc-toggle-row bundle-toggle-row">
                <button
                  type="button"
                  className={bundleRagEnabled ? "rag-toggle active rag-toggle-compact rag-toggle-library" : "rag-toggle rag-toggle-compact rag-toggle-library"}
                  title="Attiva o disattiva il Q&A Libreria su tutti i documenti contenuti nel fascicolo."
                  onClick={() => toggleBundleRag(bundle, !bundleRagEnabled)}
                >
                  <span className="switch-ui" />
                  <span className="rag-copy">
                    <strong>Q&amp;A Libreria</strong>
                  </span>
                </button>
                <button
                  type="button"
                  className={bundleCompetenzeEnabled ? "rag-toggle active rag-toggle-compact rag-toggle-library" : "rag-toggle rag-toggle-compact rag-toggle-library"}
                  title="Attiva o disattiva il Q&A Competenze su tutti i documenti contenuti nel fascicolo."
                  onClick={() => toggleBundleCompetenzeRag(bundle, !bundleCompetenzeEnabled)}
                >
                  <span className="switch-ui" />
                  <span className="rag-copy">
                    <strong>Q&amp;A Competenze</strong>
                  </span>
                </button>
              </div>
              <a className="secondary-button icon-button" href={`/api/library/bundle/download?bundle_key=${encodeURIComponent(bundle.bundle_key)}`}>
                <Icon name="download" />
                <span>Scarica ZIP</span>
              </a>
            </div>
          </div>
        </div>
      </article>
    );
  }

  return (
    <>
      <Hero kicker="Archivio 2" title={"Libreria <span>documentale</span>"} subtitle="Repository documentale con upload di PDF, TXT e XLSX e classificazione per analisi testuale, numerica o ibrida." description="La vista copre upload, categoria analitica, flag RAG, flag gallery, anteprima e download." cardTitle="Funzioni chiave" cardCopy="La pagina governa i documenti locali con metadati minimi ma operativi per il retrieval." items={["Upload PDF, TXT, XLSX", "Categoria analitica", "RAG, gallery e download"]} />

      <Panel title="Upload documenti" copy="Carica nuovi file nel repository e assegna subito il profilo di analisi corretto.">
        <form className="stack-form" onSubmit={uploadFiles}>
          <div className="segmented-control" role="tablist" aria-label="Categoria del documento">
            {DOC_ANALYSIS_MODES.map((item) => (
              <button key={item.value} type="button" className={uploadMode === item.value ? "segment active" : "segment"} onClick={() => setUploadMode(item.value)}>
                {item.label}
              </button>
            ))}
          </div>
          <input type="file" multiple accept=".pdf,.txt,.xlsx" onChange={(event) => setUploads(Array.from(event.target.files || []))} />
          <button className="primary-button" type="submit">Carica file</button>
        </form>
        <p className="muted-small">Categoria decide come il documento viene trattato nel RAG. `Gallery` controlla l'esposizione nella galleria finale.</p>
        <button className="secondary-button" onClick={() => onChange("library-qa")}>Vai a Q&A Libreria</button>
      </Panel>

      <Panel title="Libreria" copy="Filtra, ordina e gestisci i documenti con azioni veloci e controlli diretti.">
        <div className="stats-row">
          <div className="stat-chip"><strong>{visibleFiles.length}</strong><span>documenti visibili</span></div>
          <div className="stat-chip active"><strong>{ragDocs.length}</strong><span>inclusi nel RAG</span></div>
        </div>

        <div className="library-search-row">
          <input type="search" value={searchTerm} onChange={(event) => setSearchTerm(event.target.value)} className="library-search-input" placeholder="Cerca per nome file, estensione, percorso o categoria..." />
          <button type="button" className={sortDesc ? "filter-pill active" : "filter-pill"} onClick={() => setSortDesc((current) => !current)}>
            Ordine decrescente
          </button>
        </div>

        <div className="filter-group-row">
          <span className="filter-group-label">Sorgente documenti:</span>
          <div className="filter-tags">
            <button type="button" className={sourceFilter === "hub" ? "filter-pill active" : "filter-pill"} onClick={() => setSourceFilter("hub")}>Documenti Hub</button>
            <button type="button" className={sourceFilter === "portal" ? "filter-pill active" : "filter-pill"} onClick={() => setSourceFilter("portal")}>Documenti utenti</button>
            <button type="button" className={sourceFilter === "questionnaire" ? "filter-pill active" : "filter-pill"} onClick={() => setSourceFilter("questionnaire")}>Documenti questionario</button>
          </div>
        </div>

        <div className="library-filter-divider" />

        <div className="filter-group-row">
          <span className="filter-group-label">Formato documenti:</span>
          <div className="filter-tags">
            {availableExtensions.map((ext) => (
              <button
                key={ext}
                type="button"
                className={extFilter.includes(ext) ? "filter-pill active" : "filter-pill"}
                onClick={() => {
                  setExtFilter((current) =>
                    current.includes(ext) ? current.filter((item) => item !== ext) : [...current, ext],
                  );
                }}
              >
                {ext || "n/a"}
              </button>
            ))}
          </div>
        </div>

        <div className="list-stack">
          {sourceFilter === "hub" ? (
            <div className="history-rail-head">
              <h3>Gallery Hub</h3>
              <p>Documenti caricati direttamente nel workspace Hub.</p>
            </div>
          ) : sourceFilter === "portal" ? (
            <div className="history-rail-head">
              <h3>Gallery Utenti</h3>
              <p>Documenti e fascicoli condivisi dagli utenti verso l'Hub, con tracciamento del proprietario.</p>
            </div>
          ) : (
            <div className="history-rail-head">
              <h3>Gallery Questionari</h3>
              <p>Allegati caricati dagli utenti durante la compilazione dei questionari pubblicati dall'Hub.</p>
            </div>
          )}
          {sourceFilter === "portal" ? (
            <div className="filter-tags">
              <button type="button" className={portalKindFilter === "all" ? "filter-pill active" : "filter-pill"} onClick={() => setPortalKindFilter("all")}>Tutti</button>
              <button type="button" className={portalKindFilter === "single" ? "filter-pill active" : "filter-pill"} onClick={() => setPortalKindFilter("single")}>Documenti singoli</button>
              <button type="button" className={portalKindFilter === "bundle" ? "filter-pill active" : "filter-pill"} onClick={() => setPortalKindFilter("bundle")}>Fascicoli</button>
            </div>
          ) : null}
          <div className="list-stack">
            {sourceFilter === "portal"
              ? (
                <>
                  {visibleBundleGroups.map((bundle) => renderPortalBundleCard(bundle))}
                  {visibleSinglePortalFiles.map((item) => renderLibraryCard(item))}
                </>
              )
              : visibleFiles.map((item) => renderLibraryCard(item))}
          </div>
        </div>

        {preview ? (
          <div ref={previewRef} className="preview-panel">
            <div className="preview-panel-head">
              <strong>Anteprima documento</strong>
              <span>{previewTitle}</span>
            </div>
            <pre className="preview-box">{preview}</pre>
          </div>
        ) : null}
        {status ? <p className="status-text">{status}</p> : null}
        {error ? <p className="error-text">{error}</p> : null}
        {/* Configuratore semantic layer temporaneamente disattivato per mantenere i toggle indipendenti e stabili. */}
      </Panel>
    </>
  );
}

function LibraryQaPage() {
  const BUNDLE_SCOPE_PREFIX = "bundle::";
  const [messages, setMessages] = useSessionStorageState("qa_frt_library_history", []);
  const [collapsedTurnIds, setCollapsedTurnIds] = useSessionStorageState("qa_frt_library_collapsed_turns", []);
  const [hiddenTurnIds, setHiddenTurnIds] = useSessionStorageState("qa_frt_library_hidden_turns", []);
  const [question, setQuestion] = useState("");
  const [queryMode, setQueryMode] = useState("hybrid");
  const [files, setFiles] = useState([]);
  const [selectedDoc, setSelectedDoc] = useState("");
  const [useWholeBundle, setUseWholeBundle] = useState(true);
  const [selectedBundleDocs, setSelectedBundleDocs] = useState([]);
  const [compareMode, setCompareMode] = useState(false);
  const [selectedCompareDoc, setSelectedCompareDoc] = useState("");
  const [selectedTurnId, setSelectedTurnId] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [status, setStatus] = useState("");
  const [busySince, setBusySince] = useState(0);
  const [estimatedSeconds, setEstimatedSeconds] = useState(estimateLibraryQaSeconds({}));

  useEffect(() => {
    api("/api/library/files")
      .then((data) => setFiles(data.items || []))
      .catch((err) => setError(err.message));
  }, []);

  useEffect(() => {
    function refreshLibraryQaSources() {
      api("/api/library/files")
        .then((data) => setFiles(data.items || []))
        .catch((err) => setError(err.message));
    }
    window.addEventListener("qa-frt-library-catalog-updated", refreshLibraryQaSources);
    return () => window.removeEventListener("qa-frt-library-catalog-updated", refreshLibraryQaSources);
  }, []);

  const compatibleDocs = useMemo(() => {
    const allowedModes =
      queryMode === "hybrid" ? new Set(["textual", "numeric", "hybrid"]) : new Set([queryMode, "hybrid"]);
    return files.filter((item) => item.enabled_for_rag && allowedModes.has(item.analysis_mode || "textual"));
  }, [files, queryMode]);

  const compatibleBundleGroups = useMemo(() => {
    const grouped = new Map();
    compatibleDocs
      .filter((item) => String(item.relative_path || "").startsWith("portal::") && item.bundle_key)
      .forEach((item) => {
        const current = grouped.get(item.bundle_key) || {
          bundle_key: item.bundle_key,
          bundle_name: item.bundle_name || "Fascicolo",
          owner_name: item.owner_name || "",
          items: [],
        };
        current.items.push(item);
        grouped.set(item.bundle_key, current);
      });
    return Array.from(grouped.values()).sort((left, right) => left.bundle_name.localeCompare(right.bundle_name));
  }, [compatibleDocs]);

  const qaScopeOptions = useMemo(() => {
    const bundleOptions = compatibleBundleGroups.map((bundle) => ({
      relative_path: `${BUNDLE_SCOPE_PREFIX}${bundle.bundle_key}`,
      name: `${bundle.bundle_name} (${bundle.items.length} file)`,
      is_bundle_scope: true,
      bundle_key: bundle.bundle_key,
    }));
    return [...bundleOptions, ...compatibleDocs];
  }, [BUNDLE_SCOPE_PREFIX, compatibleBundleGroups, compatibleDocs]);

  const compareCompatibleDocs = useMemo(
    () => compatibleDocs.filter((item) => !String(item.relative_path || "").startsWith(BUNDLE_SCOPE_PREFIX) && !String(item.relative_path || "").startsWith("portal::")),
    [BUNDLE_SCOPE_PREFIX, compatibleDocs],
  );

  const selectedBundle = useMemo(() => {
    if (!selectedDoc.startsWith(BUNDLE_SCOPE_PREFIX)) {
      return null;
    }
    const bundleKey = selectedDoc.slice(BUNDLE_SCOPE_PREFIX.length);
    return compatibleBundleGroups.find((item) => item.bundle_key === bundleKey) || null;
  }, [BUNDLE_SCOPE_PREFIX, compatibleBundleGroups, selectedDoc]);

  const activeSelectedPaths = useMemo(() => {
    if (!selectedBundle) {
      return selectedDoc ? [selectedDoc] : [];
    }
    if (useWholeBundle) {
      return selectedBundle.items.map((item) => item.relative_path);
    }
    return selectedBundleDocs;
  }, [selectedBundle, selectedBundleDocs, selectedDoc, useWholeBundle]);

  useEffect(() => {
    const primaryOptions = compareMode ? compareCompatibleDocs : qaScopeOptions;
    if (!primaryOptions.length) {
      setSelectedDoc("");
      setSelectedCompareDoc("");
      return;
    }
    if (!primaryOptions.some((item) => item.relative_path === selectedDoc)) {
      setSelectedDoc(primaryOptions[0].relative_path);
    }
    if (!compareCompatibleDocs.some((item) => item.relative_path === selectedCompareDoc)) {
      const alternativeDoc = compareCompatibleDocs.find((item) => item.relative_path !== selectedDoc);
      setSelectedCompareDoc(alternativeDoc?.relative_path || "");
    }
  }, [compareCompatibleDocs, compareMode, qaScopeOptions, selectedCompareDoc, selectedDoc]);

  useEffect(() => {
    if (!selectedBundle) {
      setUseWholeBundle(true);
      setSelectedBundleDocs([]);
      return;
    }
    const nextPaths = selectedBundle.items.map((item) => item.relative_path);
    setSelectedBundleDocs((current) => {
      const filtered = current.filter((item) => nextPaths.includes(item));
      return filtered.length ? filtered : nextPaths;
    });
  }, [selectedBundle]);

  useEffect(() => {
    if (!compareMode) {
      return;
    }
    if (selectedCompareDoc && selectedCompareDoc !== selectedDoc) {
      return;
    }
    const alternativeDoc = compareCompatibleDocs.find((item) => item.relative_path !== selectedDoc);
    setSelectedCompareDoc(alternativeDoc?.relative_path || "");
  }, [compareCompatibleDocs, compareMode, selectedCompareDoc, selectedDoc]);

  const historyTurns = useMemo(() => {
    const turns = [];
    let pendingTurn = null;

    messages.forEach((message, index) => {
      if (message.role === "user") {
        if (pendingTurn) {
          turns.push(pendingTurn);
        }
        pendingTurn = {
          id: `library-turn-${index}`,
          user: message,
          assistant: null,
          messageIndexes: [index],
        };
        return;
      }

      if (!pendingTurn) {
        pendingTurn = {
          id: `library-turn-${index}`,
          user: null,
          assistant: message,
          messageIndexes: [index],
        };
        turns.push(pendingTurn);
        pendingTurn = null;
        return;
      }

      pendingTurn = {
        ...pendingTurn,
        assistant: message,
        messageIndexes: [...(pendingTurn.messageIndexes || []), index],
      };
      turns.push(pendingTurn);
      pendingTurn = null;
    });

    if (pendingTurn) {
      turns.push(pendingTurn);
    }

    return turns;
  }, [messages]);

  useEffect(() => {
    if (!historyTurns.length) {
      setSelectedTurnId("");
      return;
    }
    if (selectedTurnId && historyTurns.some((turn) => turn.id === selectedTurnId)) {
      return;
    }
    setSelectedTurnId("");
  }, [historyTurns, selectedTurnId]);

  useEffect(() => {
    const validIds = new Set(historyTurns.map((turn) => turn.id));
    setCollapsedTurnIds((current) => current.filter((id) => validIds.has(id)));
    setHiddenTurnIds((current) => current.filter((id) => validIds.has(id)));
  }, [historyTurns, setCollapsedTurnIds, setHiddenTurnIds]);

  const visibleHistoryTurns = useMemo(
    () => historyTurns.filter((turn) => !hiddenTurnIds.includes(turn.id)),
    [hiddenTurnIds, historyTurns],
  );

  const selectedTurn = useMemo(
    () => visibleHistoryTurns.find((turn) => turn.id === selectedTurnId) || null,
    [selectedTurnId, visibleHistoryTurns],
  );

  const visibleTurn = useMemo(() => {
    if (selectedTurn) {
      return selectedTurn;
    }
    if (busy && visibleHistoryTurns.length) {
      return visibleHistoryTurns[visibleHistoryTurns.length - 1];
    }
    return null;
  }, [busy, selectedTurn, visibleHistoryTurns]);

  function toggleSelectedTurn(turnId) {
    setSelectedTurnId((current) => (current === turnId ? "" : turnId));
  }

  function toggleCollapsedTurn(turnId) {
    setCollapsedTurnIds((current) => (
      current.includes(turnId) ? current.filter((id) => id !== turnId) : [...current, turnId]
    ));
  }

  function toggleHiddenTurn(turnId) {
    setHiddenTurnIds((current) => (
      current.includes(turnId) ? current.filter((id) => id !== turnId) : [...current, turnId]
    ));
    setSelectedTurnId((current) => (current === turnId ? "" : current));
  }

  function removeTurn(turnId) {
    const targetTurn = historyTurns.find((turn) => turn.id === turnId);
    if (!targetTurn) {
      return;
    }
    const blockedIndexes = new Set(targetTurn.messageIndexes || []);
    setMessages((current) => current.filter((_, index) => !blockedIndexes.has(index)));
    setCollapsedTurnIds((current) => current.filter((id) => id !== turnId));
    setHiddenTurnIds((current) => current.filter((id) => id !== turnId));
    setSelectedTurnId((current) => (current === turnId ? "" : current));
  }

  const selectedDocMeta = useMemo(
    () => compatibleDocs.find((item) => item.relative_path === selectedDoc) || null,
    [compatibleDocs, selectedDoc],
  );

  const selectedCompareDocMeta = useMemo(
    () => compatibleDocs.find((item) => item.relative_path === selectedCompareDoc) || null,
    [compatibleDocs, selectedCompareDoc],
  );

  const compareReady = compareMode && selectedDoc && selectedCompareDoc && selectedDoc !== selectedCompareDoc;

  useEffect(() => {
    if (!busy || !busySince) {
      return;
    }
    const update = () => {
      const elapsedSeconds = Math.max(1, Math.round((Date.now() - busySince) / 1000));
      setStatus(buildRagProgressMessage({ area: "Q&A Libreria", elapsedSeconds, estimatedSeconds }));
    };
    update();
    const timer = window.setInterval(update, 1000);
    return () => window.clearInterval(timer);
  }, [busy, busySince, estimatedSeconds]);

  async function submitQuestion(event) {
    event.preventDefault();
    const text = question.trim();
    if (!text || !selectedDoc || (compareMode && !compareReady) || (!compareMode && selectedBundle && !activeSelectedPaths.length)) {
      return;
    }
    setQuestion("");
    setBusy(true);
    setError("");
    const selectedCount = compareMode ? 2 : Math.max(1, activeSelectedPaths.length || 1);
    const eta = estimateLibraryQaSeconds({ queryMode, compareMode, selectedCount });
    const startedAt = Date.now();
    setEstimatedSeconds(eta);
    setBusySince(startedAt);
    setStatus(buildRagProgressMessage({ area: "Q&A Libreria", elapsedSeconds: 0, estimatedSeconds: eta }));
    setSelectedTurnId("");
    setMessages((current) => [...current, { role: "user", content: text }]);
    try {
      const data = await api("/api/library/ask", {
        method: "POST",
        timeout_ms: 180000,
        json: {
          question: text,
          query_mode: queryMode,
          relative_path: compareMode || activeSelectedPaths.length !== 1 ? null : activeSelectedPaths[0] || null,
          compare_mode: compareMode,
          relative_paths: compareMode ? [selectedDoc, selectedCompareDoc].filter(Boolean) : activeSelectedPaths.length > 1 ? activeSelectedPaths : null,
        },
      });
      setMessages((current) => [...current, { role: "assistant", content: data.answer }]);
      setStatus(
        data?.meta?.fallback_used
          ? "Q&A Libreria: risposta completata con fallback locale dopo un timeout del modello."
          : `Q&A Libreria: risposta pronta in ${Math.max(1, Math.round((Date.now() - startedAt) / 1000))} sec.`,
      );
    } catch (err) {
      setError(err.message);
      setStatus("");
    } finally {
      setBusy(false);
      setBusySince(0);
    }
  }

  return (
    <>
      <Hero kicker="Analisi 3" title={"Q&amp;A <span>Libreria</span>"} subtitle="Esperienza conversazionale sui documenti utente abilitati al retrieval locale." description="La pagina puo interrogare documenti testuali, rapporti numerici estratti dai fogli Excel o una combinazione delle due sorgenti." cardTitle="Come risponde" cardCopy="Il backend seleziona chunk coerenti con la modalita scelta e genera la risposta basandosi solo su quel contesto." items={["Testi", "Dati numerici", "Risposta basata sul contesto selezionato"]} />

      <div className="history-layout">
        <Panel title="Chat documentale" copy="Usa questa vista per interrogare i documenti marcati con il flag RAG nella libreria.">
          <div className="stack-form qa-mode-strip">
            <label>Modalita di interrogazione</label>
            <div className="segmented-control" role="tablist" aria-label="Modalita RAG">
              {DOC_ANALYSIS_MODES.map((item) => (
                <button key={item.value} type="button" className={queryMode === item.value ? "segment active" : "segment"} onClick={() => setQueryMode(item.value)}>
                  {item.label}
                </button>
              ))}
            </div>
            <label className="checkbox-row compare-documents-row">
              <input type="checkbox" checked={compareMode} onChange={(event) => setCompareMode(event.target.checked)} />
              <span><strong>Confronta due documenti</strong><br />Attiva due selettori e instrada il backend sul confronto A vs B.</span>
            </label>
            <label>Documento da interrogare</label>
            <select value={selectedDoc} onChange={(event) => setSelectedDoc(event.target.value)} disabled={!(compareMode ? compareCompatibleDocs.length : qaScopeOptions.length)}>
              {(compareMode ? compareCompatibleDocs.length : qaScopeOptions.length) ? (
                (compareMode ? compareCompatibleDocs : qaScopeOptions).map((item) => (
                  <option key={item.relative_path} value={item.relative_path}>{item.name}</option>
                ))
              ) : (
                <option value="">Nessun documento compatibile</option>
              )}
            </select>
            {!compareMode && selectedBundle ? (
              <div className="bundle-qa-selector">
                <label className="checkbox-row compare-documents-row">
                  <input type="checkbox" checked={useWholeBundle} onChange={(event) => setUseWholeBundle(event.target.checked)} />
                  <span><strong>Intero fascicolo</strong><br />Se disattivi, puoi scegliere solo alcuni file del fascicolo.</span>
                </label>
                {!useWholeBundle ? (
                  <div className="bundle-qa-checklist">
                    {selectedBundle.items.map((item) => (
                      <label key={item.relative_path} className="bundle-qa-item">
                        <input
                          type="checkbox"
                          checked={selectedBundleDocs.includes(item.relative_path)}
                          onChange={(event) => {
                            setSelectedBundleDocs((current) =>
                              event.target.checked
                                ? [...current, item.relative_path]
                                : current.filter((path) => path !== item.relative_path),
                            );
                          }}
                        />
                        <span>{item.name}</span>
                      </label>
                    ))}
                  </div>
                ) : null}
                <p className="history-meta">
                  {useWholeBundle
                    ? `Il Q&A usera tutti i ${selectedBundle.items.length} documenti del fascicolo selezionato.`
                    : `${selectedBundleDocs.length} documenti selezionati nel fascicolo per questa interrogazione.`}
                </p>
              </div>
            ) : null}
            {compareMode ? (
              <>
                <label>Documento da confrontare</label>
                <select value={selectedCompareDoc} onChange={(event) => setSelectedCompareDoc(event.target.value)} disabled={compareCompatibleDocs.length < 2}>
                  {compareCompatibleDocs.length >= 2 ? (
                    compareCompatibleDocs
                      .filter((item) => item.relative_path !== selectedDoc)
                      .map((item) => (
                        <option key={item.relative_path} value={item.relative_path}>{item.name}</option>
                      ))
                  ) : (
                    <option value="">Servono almeno due documenti compatibili</option>
                  )}
                </select>
                <p className="history-meta">
                  {selectedDocMeta && selectedCompareDocMeta
                    ? `Confronto attivo: ${selectedDocMeta.extension || "file"} vs ${selectedCompareDocMeta.extension || "file"}`
                    : "Seleziona due documenti distinti per attivare il confronto."}
                </p>
              </>
            ) : null}
          </div>
          {visibleTurn ? (
            <>
              {selectedTurn ? (
                <div className="chat-selection-toolbar">
                  <span>Conversazione selezionata dallo storico</span>
                  <button className="secondary-button" type="button" onClick={() => setSelectedTurnId("")}>Chiudi</button>
                </div>
              ) : busy ? (
                <div className="chat-selection-toolbar">
                  <span>Richiesta in elaborazione</span>
                </div>
              ) : null}
              <ChatLog messages={[visibleTurn.user, visibleTurn.assistant].filter(Boolean)} busy={busy && !visibleTurn.assistant} exportSource="Q&A Libreria" />
            </>
          ) : (
            <div className="chat-log chat-log-empty">
              <div className="chat-empty-state">
                <strong>Nessuna conversazione aperta</strong>
                <p>Seleziona una voce dallo Storico sessione per consultare domanda e risposta.</p>
              </div>
            </div>
          )}
          <form className="chat-form" onSubmit={submitQuestion}>
            <textarea value={question} onChange={(event) => setQuestion(event.target.value)} placeholder="Fai una domanda sui documenti caricati in Libreria..." rows={3} />
            <button className="primary-button" type="submit" disabled={busy || !selectedDoc || (compareMode && !compareReady)}>
              {busy ? "Recupero..." : "Invia"}
            </button>
          </form>
          {status ? <p className="status-text">{status}</p> : null}
          {error ? <p className="error-text">{error}</p> : null}
        </Panel>

        <ConversationHistoryRail
          title="Storico sessione"
          subtitle="Domande e risposte del RAG documentale nella sessione corrente."
          items={visibleHistoryTurns.map((turn, index) => ({
            id: turn.id,
            role: turn.user ? "user" : "assistant",
            title: turn.user ? `Conversazione ${index + 1}` : `Risposta ${index + 1}`,
            content: turn.user?.content || turn.assistant?.content || "",
            meta: turn.assistant ? "Domanda + risposta" : "In attesa di risposta",
            collapsed: collapsedTurnIds.includes(turn.id),
          }))}
          selectedId={selectedTurnId}
          onSelect={toggleSelectedTurn}
          onToggleCollapse={toggleCollapsedTurn}
          onToggleHidden={toggleHiddenTurn}
          renderItemActions={(item) => (
            <button
              type="button"
              className="history-item-action"
              aria-label="Elimina conversazione"
              title="Elimina conversazione"
              onClick={(event) => {
                event.stopPropagation();
                removeTurn(item.id);
              }}
            >
              <Icon name="trash" />
            </button>
          )}
          hiddenCount={hiddenTurnIds.length}
          onResetHidden={() => setHiddenTurnIds([])}
          emptyCopy="Nessuna domanda nella sessione corrente."
        />
      </div>
    </>
  );
}

const REPORT_SOURCE_FILTERS = ["Libreria locale", "QA locale", "Repository utenti", "Questionari"];
const REPORT_FLOW_ACTIONS = {
  scoping: [
    { value: "1", label: "Aggiungi tabella" },
    { value: "2", label: "Modifica sezione" },
    { value: "3", label: "Cambia struttura" },
    { value: "4", label: "Finalizza struttura" },
  ],
  awaiting_confirmation: [
    { value: "yes", label: "Genera report" },
    { value: "no", label: "Torna alle modifiche" },
  ],
};

function describeReportAgentStatus(agentStatus, hasReport = false) {
  if (hasReport) {
    return "Report completato. Il file finale e pronto.";
  }
  if (agentStatus === "scoping") {
    return "Il Report Agent sta costruendo o affinando la struttura del report.";
  }
  if (agentStatus === "awaiting_confirmation") {
    return "La struttura e pronta: puoi confermare la generazione del report finale.";
  }
  if (agentStatus === "reporting" || agentStatus === "structuring") {
    return "Generazione del report in corso. Questa fase puo richiedere piu tempo del normale.";
  }
  if (agentStatus === "completed") {
    return "Elaborazione completata.";
  }
  return "";
}

function createReportConversation(chatId = "") {
  const stamp = `${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
  const now = new Date().toISOString();
  return {
    id: `report_session_${stamp}`,
    chatId,
    messages: [],
    backendStatus: "idle",
    statusMessage: chatId ? "Nuova sessione report avviata." : "Creazione della sessione in corso...",
    taskId: "",
    createdAt: now,
    updatedAt: now,
  };
}

function ReportAgentPage() {
  const [reportSessions, setReportSessions] = useSessionStorageState("qa_frt_report_sessions", []);
  const [activeSessionId, setActiveSessionId] = useSessionStorageState("qa_frt_report_active_session", "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [busySince, setBusySince] = useState(0);
  const [estimatedSeconds, setEstimatedSeconds] = useState(estimateReportAgentSeconds({}));
  const [useDefaultPrompt, setUseDefaultPrompt] = useState(true);
  const [reportPrompt, setReportPrompt] = useState("");
  // const [quickPrompt, setQuickPrompt] = useState("");
  // COMMENTO: Stato del generatore rapido di grafici mantenuto a codice ma disattivato dalla UI del Report Agent.
  const [sourceFilter, setSourceFilter] = useState("Libreria locale");
  const [selectedSourceLabel, setSelectedSourceLabel] = useState("Nessuna tabella preselezionata");
  const [sourcesVersion, setSourcesVersion] = useState("");
  const [sources, setSources] = useState([]);
  // const [chartMetadata, setChartMetadata] = useState(null);
  // const [builderPreview, setBuilderPreview] = useState(null);
  // const [builderConfig, setBuilderConfig] = useState({
  //   dataset_name: "",
  //   chart_type: "Bar chart",
  //   x_column: "",
  //   y_column: "",
  //   series_column: "",
  //   aggregation: "Somma",
  //   sort_order: "Decrescente",
  //   palette: "Blu QA",
  //   custom_color: "#1e3a5f",
  //   show_totals: true,
  //   show_legend: true,
  //   legend_title: "Legenda",
  //   top_n: 12,
  //   width: 12,
  //   height: 7,
  //   label_font_size: 10,
  //   title: "",
  //   x_axis_label: "",
  //   y_axis_label: "",
  // });
  // COMMENTO: Stato del builder grafico mantenuto a codice ma disattivato dalla UI del Report Agent.

  const activeSession = useMemo(
    () => reportSessions.find((session) => session.id === activeSessionId) || null,
    [activeSessionId, reportSessions],
  );

  const chatId = activeSession?.chatId || "";
  const messages = activeSession?.messages || [];
  const backendStatus = activeSession?.backendStatus || "idle";
  const status = activeSession?.statusMessage || "";
  const activeTaskId = activeSession?.taskId || "";

  function updateSessionById(sessionId, updater) {
    setReportSessions((current) => current.map((session) => {
      if (session.id !== sessionId) {
        return session;
      }
      const nextPatch = typeof updater === "function" ? updater(session) || {} : updater || {};
      return {
        ...session,
        ...nextPatch,
        updatedAt: new Date().toISOString(),
      };
    }));
  }

  async function createAndActivateReportSession() {
    setError("");
    const placeholder = createReportConversation("");
    setReportSessions((current) => [placeholder, ...current]);
    setActiveSessionId(placeholder.id);
    try {
      const data = await api("/api/report-agent/session/new", { method: "POST" });
      updateSessionById(placeholder.id, {
        chatId: data.chat_id,
        statusMessage: "Nuova sessione report avviata.",
        backendStatus: "idle",
        taskId: "",
      });
      return data.chat_id;
    } catch (err) {
      updateSessionById(placeholder.id, {
        statusMessage: "Creazione della sessione non riuscita.",
        backendStatus: "idle",
        taskId: "",
      });
      setError(err.message || "Impossibile creare una nuova sessione report.");
      return "";
    }
  }

  useEffect(() => {
    if (reportSessions.length) {
      return;
    }
    createAndActivateReportSession();
  }, [reportSessions.length]);

  useEffect(() => {
    if (!reportSessions.length) {
      if (activeSessionId) {
        setActiveSessionId("");
      }
      return;
    }
    if (!activeSessionId || !reportSessions.some((session) => session.id === activeSessionId)) {
      setActiveSessionId(reportSessions[0].id);
    }
  }, [activeSessionId, reportSessions, setActiveSessionId]);

  useEffect(() => {
    if (!activeTaskId || !activeSessionId) {
      return undefined;
    }

    setBusy(true);
    setBusySince((current) => current || Date.now());

    let cancelled = false;

    const pollTask = async () => {
      try {
        const task = await api(`/api/report-agent/tasks/${encodeURIComponent(activeTaskId)}`, { timeout_ms: 30000 });
        if (cancelled) {
          return;
        }

        if (task.status === "completed") {
          const result = task.result || {};
          updateSessionById(activeSessionId, (session) => ({
            taskId: "",
            backendStatus: result.agent_status || "completed",
            statusMessage: result.message || "Report completato.",
            messages: [...(session.messages || []), { role: "assistant", content: result.message || "Report completato.", report: result.report || null }],
          }));
          setBusy(false);
          setBusySince(0);
          if (result.report?.url) {
            notifyApp("Report generato correttamente.", "success");
          }
          return;
        }

        if (task.status === "failed") {
          updateSessionById(activeSessionId, (session) => ({
            taskId: "",
            backendStatus: "error",
            statusMessage: task.error || task.message || "Generazione del report non riuscita.",
            messages: [...(session.messages || []), { role: "assistant", content: task.error || task.message || "Generazione del report non riuscita." }],
          }));
          setBusy(false);
          setBusySince(0);
          return;
        }

        updateSessionById(activeSessionId, {
          backendStatus: "generating",
          statusMessage: String(task.message || ""),
        });
      } catch (err) {
        if (!cancelled) {
          setError(err.message || "Impossibile monitorare il progresso del report.");
        }
      }
    };

    pollTask();
    const timer = window.setInterval(pollTask, 2500);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [activeSessionId, activeTaskId]);

  useEffect(() => {
    if (!busy || !busySince || !activeSessionId) {
      return undefined;
    }
    const update = () => {
      const elapsedSeconds = Math.max(1, Math.round((Date.now() - busySince) / 1000));
      if (backendStatus === "generating" || backendStatus === "scoping" || backendStatus === "awaiting_confirmation") {
        updateSessionById(activeSessionId, {
          statusMessage: buildReportProgressMessage({ elapsedSeconds, estimatedSeconds, backendStatus }),
        });
      }
    };
    update();
    const timer = window.setInterval(update, 1000);
    return () => window.clearInterval(timer);
  }, [activeSessionId, backendStatus, busy, busySince, estimatedSeconds]);

  async function loadSources() {
    try {
      const data = await api("/api/report-agent/sources");
      setSources(data.items || []);
      setSourcesVersion(data.sources_version || "");
    } catch (err) {
      setError(err.message);
    }
  }

  useEffect(() => {
    loadSources();
  }, []);

  const sourceOptions = useMemo(() => {
    const base = [{ label: "Nessuna tabella preselezionata", table_name: "", description: "", source: "" }];
    return base.concat(sources);
  }, [sources]);

  const filteredSourceOptions = useMemo(
    () => sourceOptions.filter((item) => !item.source || item.source === sourceFilter),
    [sourceFilter, sourceOptions],
  );

  useEffect(() => {
    if (!filteredSourceOptions.some((item) => item.label === selectedSourceLabel)) {
      setSelectedSourceLabel(filteredSourceOptions[0]?.label || "Nessuna tabella preselezionata");
    }
  }, [filteredSourceOptions, selectedSourceLabel]);

  const selectedSourceMeta = useMemo(
    () => sourceOptions.find((item) => item.label === selectedSourceLabel) || sourceOptions[0],
    [selectedSourceLabel, sourceOptions],
  );

  /*
  useEffect(() => {
    const resourceName = selectedSourceMeta?.table_name;
    if (!resourceName) {
      setChartMetadata(null);
      setBuilderPreview(null);
      return;
    }
    api(`/api/report-agent/chart-builder?resource_name=${encodeURIComponent(resourceName)}`)
      .then((data) => setChartMetadata(data))
      .catch((err) => setError(err.message));
  }, [selectedSourceMeta?.table_name, sourcesVersion]);

  const datasetOptions = chartMetadata?.datasets || [];
  const selectedDatasetMeta = useMemo(
    () => datasetOptions.find((item) => item.name === builderConfig.dataset_name) || datasetOptions[0] || null,
    [builderConfig.dataset_name, datasetOptions],
  );

  useEffect(() => {
    if (!selectedDatasetMeta) {
      return;
    }
    const xCandidates = buildXCandidates(selectedDatasetMeta);
    const yCandidates = ["", ...(selectedDatasetMeta.numeric_columns || [])];
    const seriesCandidates = ["", ...(selectedDatasetMeta.categorical_columns || []).filter((item) => item !== xCandidates[0])];
    setBuilderConfig((current) => ({
      ...current,
      dataset_name: selectedDatasetMeta.name,
      chart_type: current.chart_type || chartMetadata?.chart_types?.[0] || "Bar chart",
      x_column: current.x_column && selectedDatasetMeta.columns.includes(current.x_column) ? current.x_column : xCandidates[0] || "",
      y_column: current.y_column && yCandidates.includes(current.y_column) ? current.y_column : yCandidates[0] || "",
      series_column: current.series_column && seriesCandidates.includes(current.series_column) ? current.series_column : seriesCandidates[0] || "",
      title: current.title || `${current.chart_type || "Bar chart"} - ${selectedDatasetMeta.name}`,
      x_axis_label: current.x_axis_label || xCandidates[0] || "",
      y_axis_label: current.y_axis_label || yCandidates[0] || "Conteggio righe",
    }));
  }, [chartMetadata?.chart_types, selectedDatasetMeta]);

  const xCandidates = selectedDatasetMeta ? buildXCandidates(selectedDatasetMeta) : [];
  const yCandidates = selectedDatasetMeta ? ["", ...(selectedDatasetMeta.numeric_columns || [])] : [""];
  const seriesCandidates = selectedDatasetMeta
    ? ["", ...(selectedDatasetMeta.categorical_columns || []).filter((item) => item !== builderConfig.x_column)]
    : [""];
  */
  // COMMENTO: Metadata e stato del builder grafico restano commentati per eventuale riattivazione futura, ma non sono piu usati dalla pagina.

  function appendUserMessage(sessionId, content) {
    updateSessionById(sessionId, (session) => ({
      messages: [...(session.messages || []), { role: "user", content }],
    }));
  }

  function appendAssistantMessage(sessionId, content, extra = {}) {
    updateSessionById(sessionId, (session) => ({
      messages: [...(session.messages || []), { role: "assistant", content, ...extra }],
      statusMessage: describeReportAgentStatus(extra.agentStatus || session.backendStatus || "idle", Boolean(extra.report)),
      taskId: extra.taskId || session.taskId || "",
    }));
  }

  async function refreshSources() {
    setError("");
    if (activeSessionId) {
      updateSessionById(activeSessionId, { statusMessage: "" });
    }
    try {
      await api("/api/report-agent/sources/refresh", { method: "POST" });
      await loadSources();
      if (activeSessionId) {
        updateSessionById(activeSessionId, { statusMessage: "Sorgenti rilette correttamente." });
      }
    } catch (err) {
      setError(err.message);
    }
  }

  async function resetSession() {
    setError("");
    if (activeSession?.chatId) {
      try {
        await api("/api/report-agent/session/reset", { method: "POST", json: { chat_id: activeSession.chatId } });
      } catch {
        // Ignore backend reset failures when creating a fresh local session.
      }
    }
    try {
      setReportPrompt("");
      await createAndActivateReportSession();
    } catch (err) {
      setError(err.message);
    }
  }

  async function removeReportSession(sessionId) {
    const target = reportSessions.find((session) => session.id === sessionId);
    if (!target) {
      return;
    }
    setError("");
    if (target.chatId) {
      try {
        await api("/api/report-agent/session/reset", { method: "POST", json: { chat_id: target.chatId } });
      } catch {
        // Ignore backend cleanup failures and keep the frontend deletion responsive.
      }
    }
    const remaining = reportSessions.filter((session) => session.id !== sessionId);
    setReportSessions(remaining);
    if (activeSessionId === sessionId) {
      setActiveSessionId(remaining[0]?.id || "");
      setReportPrompt("");
      setError("");
    }
  }

  async function submitReportMessage(messageText) {
    const text = String(messageText || "").trim();
    if (!text || !activeSessionId || !chatId) {
      return;
    }
    const sessionId = activeSessionId;
    setBusy(true);
    setError("");
    const nextAgentStatus =
      text === "yes" || text === "si" || text === "s"
        ? "generating"
        : backendStatus === "scoping" || !messages.length
          ? "scoping"
          : backendStatus || "scoping";
    const eta = estimateReportAgentSeconds({
      backendStatus: nextAgentStatus,
      hasSelectedSource: Boolean(selectedSourceMeta?.table_name),
    });
    let startedBackgroundTask = false;
    setEstimatedSeconds(eta);
    setBusySince(Date.now());
    updateSessionById(sessionId, {
      statusMessage: buildReportProgressMessage({ elapsedSeconds: 0, estimatedSeconds: eta, backendStatus: nextAgentStatus }),
    });
    appendUserMessage(sessionId, text);
    try {
      const data = await api("/api/report-agent/message", {
        method: "POST",
        timeout_ms: 900000,
        json: {
          chat_id: chatId,
          user_message: text,
          selected_table_meta: selectedSourceMeta,
          use_default_prompt: useDefaultPrompt,
          auto_confirm_generation: false,
        },
      });
      updateSessionById(sessionId, {
        backendStatus: data.agent_status || "idle",
        statusMessage:
          data.task_id
            ? buildReportProgressMessage({
              elapsedSeconds: 0,
              estimatedSeconds: estimateReportAgentSeconds({ backendStatus: "generating", hasSelectedSource: Boolean(selectedSourceMeta?.table_name) }),
              backendStatus: "generating",
            })
            : describeReportAgentStatus(data.agent_status || "idle", Boolean(data.report)),
        taskId: data.task_id || "",
      });
      startedBackgroundTask = Boolean(data.task_id);
      appendAssistantMessage(sessionId, data.message, {
        report: data.report || null,
        agentStatus: data.agent_status || "idle",
        taskId: data.task_id || "",
      });
      if (data.task_id) {
        setEstimatedSeconds(estimateReportAgentSeconds({ backendStatus: "generating", hasSelectedSource: Boolean(selectedSourceMeta?.table_name) }));
      } else if (data.report?.url) {
        notifyApp("Report generato correttamente.", "success");
        try {
          window.open(data.report.url, "_blank", "noopener,noreferrer");
        } catch {
          // Ignore popup/open failures and keep the download action visible in chat.
        }
      }
    } catch (err) {
      setError(err.message);
      updateSessionById(sessionId, { statusMessage: "" });
    } finally {
      if (!startedBackgroundTask) {
        setBusy(false);
        setBusySince(0);
      }
    }
  }

  async function handleReportSubmit(event) {
    event.preventDefault();
    const text = reportPrompt.trim();
    if (!text) {
      return;
    }
    setReportPrompt("");
    await submitReportMessage(text);
  }

  /*
  async function generateQuickChart() {
    const text = quickPrompt.trim();
    if (!text || !selectedSourceMeta?.table_name) {
      setError("Seleziona una sorgente e inserisci una richiesta per il grafico rapido.");
      return;
    }
    setBusy(true);
    setError("");
    appendUserMessage(text);
    try {
      const data = await api("/api/report-agent/chart/quick", {
        method: "POST",
        json: { resource_name: selectedSourceMeta.table_name, prompt: text },
      });
      appendAssistantMessage(
        data.status === "success" ? data.summary || "Grafico rapido generato." : `Grafico rapido non generato: ${data.error || "errore sconosciuto"}`,
        { chart: data.chart || null, contract: data.contract || null },
      );
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }
  */
  // COMMENTO: Il generatore rapido resta disponibile nel codice per eventuale riattivazione futura, ma non viene piu esposto nella pagina.

  /*
  function updateBuilderField(key, value) {
    setBuilderConfig((current) => ({ ...current, [key]: value }));
  }

  async function previewConfiguredChart() {
    if (!selectedSourceMeta?.table_name || !builderConfig.dataset_name) {
      return;
    }
    setBusy(true);
    setError("");
    try {
      const data = await api("/api/report-agent/chart/configurable", {
        method: "POST",
        json: { resource_name: selectedSourceMeta.table_name, chart_config: normalizeBuilderConfig(builderConfig) },
      });
      setBuilderPreview(data);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  async function generateConfiguredChart() {
    if (!selectedSourceMeta?.table_name || !builderConfig.dataset_name) {
      setError("Seleziona una sorgente e configura il grafico.");
      return;
    }
    setBusy(true);
    setError("");
    appendUserMessage(
      `[Builder grafico] Dataset: ${builderConfig.dataset_name} | Tipo: ${builderConfig.chart_type} | X: ${builderConfig.x_column} | Y: ${builderConfig.y_column || "Conteggio righe"}`,
    );
    try {
      const data = await api("/api/report-agent/chart/configurable", {
        method: "POST",
        json: { resource_name: selectedSourceMeta.table_name, chart_config: normalizeBuilderConfig(builderConfig) },
      });
      setBuilderPreview(data);
      appendAssistantMessage(
        data.status === "success"
          ? "Grafico configurato generato localmente dalla sorgente selezionata."
          : `Grafico configurato non generato: ${data.error || "errore sconosciuto"}`,
        { chart: data.chart || null },
      );
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }
  */
  // COMMENTO: Le funzioni del builder grafico sono conservate commentate per uso futuro ma rimosse dall'UX corrente.

  return (
    <>
      <Hero kicker="Analisi 4" title={"Report <span>Agent</span>"} subtitle="Scoping conversazionale e generazione del report finale nella stessa web app." description="La pagina React sostituisce la console Streamlit del report agent e continua a usare orchestratore e chart bridge Python." cardTitle="Workflow report" cardCopy="Brief iniziale, refining della struttura, conferma finale e download degli artefatti avvengono nello stesso flusso." items={["Brief del report", "Refining struttura", "Download DOCX finale"]} />

      <Panel title="Configurazione" copy="Seleziona la sorgente locale, inclusi i documenti dei questionari, e definisci il comportamento della sessione reportistica.">
        <div className="report-settings-grid">
          <label className="checkbox-row compare-documents-row">
            <input type="checkbox" checked={useDefaultPrompt} onChange={(event) => setUseDefaultPrompt(event.target.checked)} />
            <span><strong>Template predefinito</strong><br />Disattiva per lasciare piu liberta alla struttura.</span>
          </label>
          <div className="doc-actions horizontal">
            <button className="secondary-button icon-button" type="button" onClick={refreshSources}><Icon name="reset" /><span>Aggiorna sorgenti</span></button>
            <button className="secondary-button icon-button" type="button" onClick={resetSession}><Icon name="reset" /><span>Nuova sessione</span></button>
          </div>
        </div>

        <div className="stack-form report-config-stack">
          <label>Sorgente da sfogliare</label>
          <select value={sourceFilter} onChange={(event) => setSourceFilter(event.target.value)}>
            {REPORT_SOURCE_FILTERS.map((item) => (
              <option key={item} value={item}>{item}</option>
            ))}
          </select>

          <label>Risorsa da usare come contesto iniziale</label>
          <select value={selectedSourceLabel} onChange={(event) => setSelectedSourceLabel(event.target.value)}>
            {filteredSourceOptions.map((item) => (
              <option key={item.label} value={item.label}>{item.label}</option>
            ))}
          </select>
        </div>

        {status ? <p className="status-text">{status}</p> : null}
      </Panel>

      {/*
      <Panel title="Builder grafico" copy="Configura e genera manualmente il grafico dalla sorgente selezionata.">
        ...
      </Panel>
      */}
      {/* COMMENTO: L'intera sezione builder grafico e mantenuta commentata a codice ma rimossa dall'UX corrente del Report Agent. */}

      <div className="history-layout">
        <Panel title="Report completo" copy="La chat seguente usa l'orchestratore reportistico originale per scoping, refining e generazione DOCX.">
          {REPORT_FLOW_ACTIONS[backendStatus]?.length ? (
            <div className="button-grid report-flow-grid">
              {REPORT_FLOW_ACTIONS[backendStatus].map((action) => (
                <button key={action.value} className="primary-button" type="button" disabled={busy} onClick={() => submitReportMessage(action.value)}>
                  {action.label}
                </button>
              ))}
            </div>
          ) : null}

          <ChatLog messages={messages} busy={busy} />

          <form className="chat-form" onSubmit={handleReportSubmit}>
            <textarea value={reportPrompt} onChange={(event) => setReportPrompt(event.target.value)} placeholder="Descrivi il report che vuoi generare, oppure continua il refining della struttura..." rows={3} />
            <button className="primary-button" type="submit" disabled={busy || !chatId}>
              {busy ? "Report agent..." : "Invia al Report Agent"}
            </button>
          </form>
        </Panel>

        <ConversationHistoryRail
          title="Storico conversazioni"
          subtitle="Sessioni reportistiche create in questa sessione del browser."
          items={reportSessions.map((session, index) => {
            const firstUserMessage = (session.messages || []).find((message) => message.role === "user")?.content || "";
            const reportsCount = (session.messages || []).filter((message) => message.report).length;
            return {
              id: session.id,
              role: "user",
              title: `Conversazione ${reportSessions.length - index}`,
              content: firstUserMessage || "Sessione pronta per una nuova richiesta.",
              meta: reportsCount ? `${reportsCount} report generati` : session.chatId ? "Sessione attiva" : "Creazione in corso",
            };
          })}
          selectedId={activeSessionId}
          onSelect={(sessionId) => {
            setActiveSessionId(sessionId);
            setError("");
          }}
          renderItemActions={(item) => (
            <button
              type="button"
              className="history-item-action"
              aria-label="Elimina conversazione"
              title="Elimina conversazione"
              onClick={(event) => {
                event.stopPropagation();
                removeReportSession(item.id);
              }}
            >
              <Icon name="trash" />
            </button>
          )}
          emptyCopy="Nessuna conversazione reportistica disponibile."
        />
      </div>
    </>
  );
}

function ChatLog({
  messages,
  busy,
  hiddenMessageIds = [],
  collapsedMessageIds = [],
  messageIdResolver = null,
  exportSource = "Q&A",
}) {
  const visibleMessages = messages.filter((message, index) => {
    const messageId = messageIdResolver ? messageIdResolver(message, index) : `${message.role}-${index}`;
    return !hiddenMessageIds.includes(messageId);
  });

  return (
    <div className="chat-log">
      {visibleMessages.map((message, index) => {
        const originalIndex = messages.indexOf(message);
        const messageId = messageIdResolver ? messageIdResolver(message, originalIndex) : `${message.role}-${originalIndex}`;
        const isCollapsed = collapsedMessageIds.includes(messageId);
        return (
        <article key={messageId} className={`chat-bubble ${message.role}`}>
          <div className="chat-bubble-head">
            <strong>{message.role === "user" ? "Utente" : "Assistente"}</strong>
          </div>
          {!isCollapsed ? <pre>{message.content}</pre> : null}
          {message.role === "assistant" && String(message.content || "").trim() ? (
            <div className="doc-actions horizontal">
              <button
                className="secondary-button icon-button"
                type="button"
                onClick={() => downloadChatDocx({
                  title: `${exportSource} - risposta ${originalIndex + 1}`,
                  content: message.content,
                  source: exportSource,
                }).catch((err) => notifyApp(err.message || "Export DOCX non riuscito", "warning"))}
              >
                <Icon name="download" />
                <span>Scarica DOCX</span>
              </button>
            </div>
          ) : null}
          {message.chart ? (
            <details className="artifact-toggle">
              <summary>
                <span>{message.chart.filename || "Grafico generato"}</span>
                <span>{message.role === "assistant" ? "Espandi grafico" : "Anteprima grafico"}</span>
              </summary>
              <div className="artifact-toggle-body">
                <img src={message.chart.url} alt={message.chart.filename} className="chat-artifact-image" />
                <div className="doc-actions horizontal">
                  <a className="secondary-button icon-button" href={message.chart.url} target="_blank" rel="noreferrer"><Icon name="eye" /><span>Apri PNG</span></a>
                  <a className="secondary-button icon-button" href={message.chart.url} download={message.chart.filename}><Icon name="download" /><span>Scarica PNG</span></a>
                </div>
              </div>
            </details>
          ) : null}
          {message.report ? (
            <div className="artifact-card">
              <div className="doc-icon-badge small"><Icon name="file" /></div>
              <div>
                <p>{message.report.filename}</p>
                <a className="secondary-button icon-button" href={message.report.url} download={message.report.filename}><Icon name="download" /><span>Scarica DOCX</span></a>
              </div>
            </div>
          ) : null}
        </article>
      )})}
      {busy ? (
        <div className="chat-bubble assistant">
          <strong>Assistente</strong>
          <pre>Elaborazione in corso...</pre>
        </div>
      ) : null}
    </div>
  );
}

function ConversationHistoryRail({
  title,
  subtitle,
  items,
  emptyCopy,
  selectedId = "",
  className = "",
  onSelect = null,
  renderItemActions = null,
  onToggleCollapse = null,
  onToggleHidden = null,
  hiddenCount = 0,
  onResetHidden = null,
}) {
  return (
    <aside className={`history-rail ${className}`.trim()}>
      <div className="history-rail-head">
        <h3>{title}</h3>
        <p>{subtitle}</p>
        {hiddenCount > 0 && onResetHidden ? (
          <button type="button" className="history-reset-link" onClick={onResetHidden}>
            Mostra tutte ({hiddenCount})
          </button>
        ) : null}
      </div>
      <div className="history-list">
        {items.length ? (
          items.map((item) => (
            <article
              key={item.id}
              className={`history-item ${item.role} ${selectedId === item.id ? "active" : ""} ${onSelect ? "selectable" : ""}`}
              onClick={onSelect ? () => onSelect(item.id) : undefined}
              role={onSelect ? "button" : undefined}
              tabIndex={onSelect ? 0 : undefined}
              onKeyDown={onSelect ? (event) => {
                if (event.key === "Enter" || event.key === " ") {
                  event.preventDefault();
                  onSelect(item.id);
                }
              } : undefined}
            >
              <div className="history-item-head">
                <strong>{item.title}</strong>
                {renderItemActions || onToggleCollapse || onToggleHidden ? (
                  <div className="history-item-actions">
                    {renderItemActions ? renderItemActions(item) : null}
                    {onToggleCollapse ? (
                      <button
                        type="button"
                        className="history-item-action"
                        aria-label={item.collapsed ? "Espandi conversazione" : "Riduci a icona"}
                        title={item.collapsed ? "Espandi conversazione" : "Riduci a icona"}
                        onClick={(event) => {
                          event.stopPropagation();
                          onToggleCollapse(item.id);
                        }}
                      >
                        <Icon name={item.collapsed ? "menu" : "minus"} />
                      </button>
                    ) : null}
                    {onToggleHidden ? (
                      <button
                        type="button"
                        className="history-item-action"
                        aria-label="Nascondi per questa sessione"
                        title="Nascondi per questa sessione"
                        onClick={(event) => {
                          event.stopPropagation();
                          onToggleHidden(item.id);
                        }}
                      >
                        <Icon name="eyeOff" />
                      </button>
                    ) : null}
                  </div>
                ) : null}
              </div>
              {item.meta ? <span className="history-meta">{item.meta}</span> : null}
              {!item.collapsed ? <p>{item.content}</p> : null}
            </article>
          ))
        ) : (
          <p className="muted-small">{emptyCopy}</p>
        )}
      </div>
    </aside>
  );
}

function PortalApp({ page, onChange, session, onSessionChange, hubUser, users }) {
  const [compliance, setCompliance] = useState({ accepted: true, consent_version: "", accepted_at: "" }); // Mantiene lo stato locale del consenso compliance dell'utente loggato.

  useEffect(() => { // Ricarica lo stato compliance quando cambia l'utente autenticato del portale.
    if (!session?.id) { // Se non c'e una sessione attiva non ha senso interrogare il consenso.
      setCompliance({ accepted: true, consent_version: "", accepted_at: "" }); // Evita di mostrare banner fuori dal contesto autenticato.
      return; // Interrompe il caricamento finche l'utente non accede.
    }
    api(`/api/portal/compliance?user_id=${session.id}`) // Interroga il backend per la versione di consenso attuale associata all'utente.
      .then((data) => setCompliance(data.item || { accepted: false, consent_version: "", accepted_at: "" })) // Aggiorna il frontend con lo stato reale lato server.
      .catch(() => setCompliance({ accepted: false, consent_version: "", accepted_at: "" })); // Se la lettura fallisce mostra comunque il banner in modo prudenziale.
  }, [session?.id]); // Rilancia l'effetto solo al cambio di utente.

  async function acceptCompliance() { // Registra il consenso esplicito dell'utente verso termini, audit e metadati compliance.
    if (!session?.id) { // Protegge la funzione da invocazioni senza utente valido.
      return; // Esce senza fare chiamate inconsistenti.
    }
    const data = await api("/api/portal/compliance/accept", { method: "POST", json: { user_id: session.id } }); // Persiste il consenso lato server con audit e metadati di richiesta.
    setCompliance(data.item || { accepted: true, consent_version: "", accepted_at: "" }); // Aggiorna lo stato locale dopo la conferma riuscita.
  }

  return (
    <div className="portal-shell">
      <aside className="portal-sidebar">
        <div className="portal-brand">
          <h1>Rome Technopole</h1>
          <p>Portale utenti per repository tecnico-scientifico, bacheca condivisa e dialogo con l'Hub.</p>
        </div>

        {session ? (
          <>
            <div className="portal-user-card">
              <strong>{session.name}</strong>
              <span>{session.organization || session.email}</span>
            </div>
            <div className="portal-nav">
              {[
                ["repository", "Repository"],
                ["questionnaires", "Questionari"],
                ["board", "Bacheca"],
                ["dialogue", "Dialogo Hub"],
              ].map(([id, label]) => (
                <button key={id} className={page === id ? "sidebar-item active" : "sidebar-item"} onClick={() => onChange(id)}>
                  <span>{label}</span>
                </button>
              ))}
            </div>
            <button className="secondary-button" type="button" onClick={() => onSessionChange(null)}>
              Esci dal portale
            </button>
          </>
        ) : (
          <div className="portal-login-copy">
            <p>Accesso dedicato agli utenti registrati. L'app Hub resta separata su `/`.</p>
          </div>
        )}
      </aside>

      <main className="portal-main">
        {!session ? (
          <PortalAuthPage onSessionChange={onSessionChange} />
        ) : (
          <>
            {!compliance.accepted ? <PortalComplianceBanner onAccept={acceptCompliance} /> : null}
            {page === "repository" && <PortalRepositoryPage session={session} />}
            {page === "questionnaires" && <PortalQuestionnairesPage session={session} />}
            {page === "board" && <PortalBoardPage session={session} users={users} />}
            {page === "dialogue" && <PortalDialoguePage session={session} hubUser={hubUser} />}
          </>
        )}
      </main>
    </div>
  );
}

function PortalComplianceBanner({ onAccept }) { // Rende il banner di compliance richiesto dal portale prima dell'uso completo delle funzioni collaborative.
  return (
    <section className="compliance-banner">
      <div>
        <strong>Consenso compliance richiesto</strong>
        <p>Continuando confermi tracciamento audit su login, upload, download, eliminazioni e pubblicazioni, oltre al trattamento dei metadati di conformita del repository.</p>
      </div>
      <button className="primary-button" type="button" onClick={onAccept}>Accetto e continuo</button>
    </section>
  );
}

function PortalAuthPage({ onSessionChange }) {
  const [mode, setMode] = useState("login");
  const [form, setForm] = useState({ name: "", organization: "", email: "", password: "" });
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(event) {
    event.preventDefault();
    setError("");
    setBusy(true);
    try {
      const formData = new FormData(event.currentTarget);
      const submitted = {
        name: String(formData.get("name") || form.name || "").trim(),
        organization: String(formData.get("organization") || form.organization || "").trim(),
        email: String(formData.get("email") || form.email || "").trim(),
        password: String(formData.get("password") || form.password || ""),
      };
      const endpoint = mode === "login" ? "/api/portal/login" : "/api/portal/register";
      const payload =
        mode === "login"
          ? { email: submitted.email, password: submitted.password }
          : submitted;
      const data = await api(endpoint, { method: "POST", json: payload });
      onSessionChange(data.user);
      notifyApp(mode === "login" ? "Accesso eseguito correttamente." : "Account creato correttamente.", "success");
    } catch (err) {
      setError(err.message);
      notifyApp(err.message || "Accesso non riuscito.", "warning");
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <Hero
        kicker="Portale utenti"
        title={"Repository <span>collaborativo</span>"}
        subtitle="Area separata dall'app Hub, con registrazione locale, documenti, bacheca e dialogo con Rome Technopole."
        description="Questo accesso serve agli enti e ai ricercatori che caricano contributi, pubblicazioni e risultati di progetto nel repository tecnico-scientifico comune."
        cardTitle="Funzioni disponibili"
        cardCopy="Ogni utente puo gestire il proprio repository, pubblicare contenuti in bacheca o mantenerli riservati all'Hub."
        items={["Registrazione locale", "Repository personale", "Bacheca e dialogo Hub"]}
      />

      <Panel title={mode === "login" ? "Accedi" : "Registrati"} copy="MVP locale con sessione browser. In futuro il backend puo essere collegato a un vero sistema account.">
        <form className="stack-form portal-auth-form" onSubmit={submit}>
          {mode === "register" ? <input name="name" autoComplete="organization-title" placeholder="Nome ente o referente" value={form.name} onChange={(event) => setForm((current) => ({ ...current, name: event.target.value }))} /> : null}
          {mode === "register" ? <input name="organization" autoComplete="organization" placeholder="Organizzazione" value={form.organization} onChange={(event) => setForm((current) => ({ ...current, organization: event.target.value }))} /> : null}
          <input name="email" type="email" autoComplete="email username" placeholder="Email" value={form.email} onChange={(event) => setForm((current) => ({ ...current, email: event.target.value }))} />
          <input name="password" type="password" autoComplete={mode === "login" ? "current-password" : "new-password"} placeholder="Password" value={form.password} onChange={(event) => setForm((current) => ({ ...current, password: event.target.value }))} />
          <div className="doc-actions horizontal">
            <button className="primary-button" type="submit" disabled={busy}>{busy ? "Attendi..." : mode === "login" ? "Accedi" : "Crea account"}</button>
            <button className="secondary-button" type="button" disabled={busy} onClick={() => setMode((current) => (current === "login" ? "register" : "login"))}>
              {mode === "login" ? "Nuova registrazione" : "Ho gia un accesso"}
            </button>
          </div>
          {error ? <p className="error-text">{error}</p> : null}
        </form>
      </Panel>
    </>
  );
}

function PortalRepositoryPage({ session }) {
  const [documents, setDocuments] = useState([]);
  const [preview, setPreview] = useState("");
  const [uploadKind, setUploadKind] = useState("document");
  const [form, setForm] = useState({
    title: "",
    description: "",
    category: "Pubblicazioni",
    customCategory: "",
    bundle_name: "",
    visibility: "hub",
    access_right: "restricted",
    license_name: "",
    custom_license: "",
    rights_holder: "",
    embargo_until: "",
    rights_notes: "",
    public_share_confirmed: false,
    analysis_mode: "textual",
  });
  const [files, setFiles] = useState([]);
  const [archiveKindFilter, setArchiveKindFilter] = useState("all");
  const [error, setError] = useState("");
  const selectedCategoryInfo = PORTAL_CATEGORY_INFO[form.category] || "";
  const selectedAccessRightInfo = PORTAL_ACCESS_RIGHT_INFO[form.access_right] || "";
  const selectedLicenseInfo = PORTAL_LICENSE_INFO[form.license_name] || "";

  async function loadDocuments() {
    const data = await api(`/api/portal/documents?requester_user_id=${session.id}&requester_role=user&owner_only=true`);
    setDocuments(data.items || []);
  }

  useEffect(() => {
    loadDocuments().catch((err) => setError(err.message));
  }, [session.id]);

  const visibleDocuments = useMemo(() => {
    if (archiveKindFilter === "bundle") {
      return documents.filter((item) => item.is_bundle_item);
    }
    if (archiveKindFilter === "single") {
      return documents.filter((item) => !item.is_bundle_item);
    }
    return documents;
  }, [archiveKindFilter, documents]);

  const bundleGroups = useMemo(() => {
    const grouped = new Map();
    visibleDocuments.filter((item) => item.is_bundle_item && item.bundle_key).forEach((item) => {
      const current = grouped.get(item.bundle_key) || {
        bundle_key: item.bundle_key,
        bundle_name: item.bundle_name || "Fascicolo",
        visibility: item.visibility,
        file_count: 0,
        total_size_kb: 0,
        items: [],
      };
      current.items.push(item);
      current.file_count += 1;
      current.total_size_kb += Number(item.size_kb || 0);
      grouped.set(item.bundle_key, current);
    });
    return Array.from(grouped.values()).sort((left, right) => left.bundle_name.localeCompare(right.bundle_name));
  }, [visibleDocuments]);

  const singleDocuments = useMemo(
    () => visibleDocuments.filter((item) => !item.is_bundle_item),
    [visibleDocuments],
  );

  async function upload(event) {
    event.preventDefault();
    if (!files.length) {
      setError("Seleziona almeno un file.");
      return;
    }
    const categoryValue = form.category === "Altro" ? form.customCategory.trim() : form.category;
    if (!categoryValue) {
      setError("Specifica una categoria valida.");
      return;
    }
    if ((uploadKind === "bundle" || files.length > 1) && !form.bundle_name.trim()) {
      setError("Specifica il nome del fascicolo.");
      return;
    }
    if (form.visibility === "public" && !form.public_share_confirmed) {
      setError("Conferma i diritti di condivisione prima di pubblicare il documento.");
      return;
    }
    const body = new FormData();
    body.append("owner_user_id", String(session.id));
    body.append("title", form.title || files[0].name);
    body.append("description", form.description);
    body.append("category", categoryValue);
    body.append("document_kind", uploadKind === "bundle" || files.length > 1 ? "bundle_item" : "document");
    body.append("bundle_name", form.bundle_name);
    body.append("visibility", form.visibility);
    body.append("access_right", form.access_right);
    body.append("license_name", form.license_name);
    body.append("custom_license", form.custom_license);
    body.append("rights_holder", form.rights_holder);
    body.append("embargo_until", form.embargo_until);
    body.append("rights_notes", form.rights_notes);
    body.append("public_share_confirmed", String(form.public_share_confirmed));
    body.append("analysis_mode", form.analysis_mode);
    files.forEach((item) => body.append("files", item));
    setError("");
    await fetch("/api/portal/documents/upload", { method: "POST", body }).then(async (response) => {
      if (!response.ok) {
        const payload = await response.json().catch(() => ({}));
        throw new Error(payload.detail || "Upload non riuscito");
      }
    });
    notifyApp(
      uploadKind === "bundle" || files.length > 1
        ? `Fascicolo${form.bundle_name.trim() ? ` "${form.bundle_name.trim()}"` : ""} caricato correttamente.`
        : "Documento caricato correttamente.",
      "success",
    );
    setFiles([]);
    setUploadKind("document");
    setForm({
      title: "",
      description: "",
      category: "Pubblicazioni",
      customCategory: "",
      bundle_name: "",
      visibility: "hub",
      access_right: "restricted",
      license_name: "",
      custom_license: "",
      rights_holder: "",
      embargo_until: "",
      rights_notes: "",
      public_share_confirmed: false,
      analysis_mode: "textual",
    });
    await loadDocuments();
  }

  async function showPreview(documentId) {
    const data = await api(`/api/portal/documents/${documentId}/preview?requester_user_id=${session.id}&requester_role=user`);
    setPreview(data.preview || "");
  }

  async function removeDocument(documentId) {
    await fetch(`/api/portal/documents/${documentId}?requester_user_id=${session.id}&requester_role=user`, { method: "DELETE" }).then(async (response) => {
      if (!response.ok) {
        const payload = await response.json().catch(() => ({}));
        throw new Error(payload.detail || "Eliminazione non riuscita");
      }
    });
    await loadDocuments();
  }

  return (
    <>
      <Hero kicker="Repository" title={"Documenti <span>utente</span>"} subtitle="Carica pubblicazioni, risultati di progetto e documenti tecnici nel repository condiviso con metadati minimi ma ordinati." description="Ogni documento puo essere reso pubblico nella bacheca o mantenuto visibile solo all'Hub. L'Hub lo potra poi analizzare dal proprio workspace." cardTitle="Regole di visibilita" cardCopy="Pubblico significa visibile agli altri utenti nella bacheca; Hub significa accessibile solo al Rome Technopole Hub." items={["Upload e download", "Visibilita pubblico/Hub", "Analisi disponibile lato Hub"]} />

      <Panel title="Nuovo documento o fascicolo" copy="Carica documenti singoli, immagini, presentazioni o un fascicolo multi-file con metadati condivisi. I contenuti visibili all'Hub diventano automaticamente disponibili anche nel repository Hub.">
        <form className="stack-form" onSubmit={upload}>
          <div className="segmented-control segmented-control-two" role="tablist" aria-label="Tipo caricamento repository utenti">
            <button type="button" className={uploadKind === "document" ? "segment active" : "segment"} onClick={() => setUploadKind("document")}>Documento singolo</button>
            <button type="button" className={uploadKind === "bundle" ? "segment active" : "segment"} onClick={() => setUploadKind("bundle")}>Fascicolo</button>
          </div>
          <div className="split-grid">
            <input placeholder="Titolo del documento" value={form.title} onChange={(event) => setForm((current) => ({ ...current, title: event.target.value }))} />
            <div>
              <InfoHint label="Categoria" description={selectedCategoryInfo} />
              <select value={form.category} onChange={(event) => setForm((current) => ({ ...current, category: event.target.value, customCategory: event.target.value === "Altro" ? current.customCategory : "" }))}>
                {PORTAL_CATEGORY_OPTIONS.map((item) => <option key={item} value={item}>{item}</option>)}
              </select>
            </div>
          </div>
          {form.category === "Altro" ? (
            <input
              placeholder="Specifica altra categoria"
              value={form.customCategory}
              onChange={(event) => setForm((current) => ({ ...current, customCategory: event.target.value }))}
            />
          ) : null}
          {uploadKind === "bundle" || files.length > 1 ? (
            <input
              placeholder="Nome del fascicolo"
              value={form.bundle_name}
              onChange={(event) => setForm((current) => ({ ...current, bundle_name: event.target.value }))}
            />
          ) : null}
          <textarea rows={3} placeholder="Descrizione sintetica" value={form.description} onChange={(event) => setForm((current) => ({ ...current, description: event.target.value }))} />
          <div className="split-grid">
            <select value={form.visibility} onChange={(event) => setForm((current) => ({ ...current, visibility: event.target.value }))}>
              <option value="hub">Visibile solo all'Hub</option>
              <option value="public">Visibile a tutta la piattaforma</option>
            </select>
            <select value={form.analysis_mode} onChange={(event) => setForm((current) => ({ ...current, analysis_mode: event.target.value }))}>
              {DOC_ANALYSIS_MODES.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}
            </select>
          </div>
          <div className="split-grid">
            <div>
              <InfoHint label="Diritto di accesso" description={selectedAccessRightInfo} />
              <select value={form.access_right} onChange={(event) => setForm((current) => ({ ...current, access_right: event.target.value, embargo_until: event.target.value === "embargoed" ? current.embargo_until : "" }))}>
                {PORTAL_ACCESS_RIGHT_OPTIONS.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}
              </select>
            </div>
            <div>
              <InfoHint label="Licenza / regime di riuso" description={selectedLicenseInfo || "Seleziona una licenza standard per vedere una spiegazione sintetica del regime di riuso."} />
              <select value={form.license_name} onChange={(event) => setForm((current) => ({ ...current, license_name: event.target.value, custom_license: event.target.value === "Altro" ? current.custom_license : "" }))}>
                <option value="">Licenza / regime di riuso</option>
                {PORTAL_LICENSE_OPTIONS.map((item) => <option key={item} value={item}>{item}</option>)}
              </select>
            </div>
          </div>
          {form.license_name === "Altro" ? (
            <input
              placeholder="Specifica la licenza o il regime di riuso"
              value={form.custom_license}
              onChange={(event) => setForm((current) => ({ ...current, custom_license: event.target.value }))}
            />
          ) : null}
          <div className="split-grid">
            <input placeholder="Titolare dei diritti / autore autorizzante" value={form.rights_holder} onChange={(event) => setForm((current) => ({ ...current, rights_holder: event.target.value }))} />
            {form.access_right === "embargoed" ? (
              <input type="date" value={form.embargo_until} onChange={(event) => setForm((current) => ({ ...current, embargo_until: event.target.value }))} />
            ) : (
              <input placeholder="Embargo non previsto" value="" disabled />
            )}
          </div>
          <textarea rows={2} placeholder="Note diritti / citazione richiesta / condizioni di riuso" value={form.rights_notes} onChange={(event) => setForm((current) => ({ ...current, rights_notes: event.target.value }))} />
          <label className="checkbox-row">
            <input
              type="checkbox"
              checked={form.public_share_confirmed}
              onChange={(event) => setForm((current) => ({ ...current, public_share_confirmed: event.target.checked }))}
            />
            <span>Dichiaro di avere i diritti necessari per condividere pubblicamente questo contenuto e i relativi allegati.</span>
          </label>
          {form.visibility === "public" ? (
            <p className="muted-small">Per la visibilita pubblica il backend richiede Open Access, licenza valorizzata, titolare diritti e conferma esplicita.</p>
          ) : null}
          <input type="file" multiple accept=".pdf,.txt,.xlsx,.png,.jpg,.jpeg,.gif,.webp,.ppt,.pptx" onChange={(event) => setFiles(Array.from(event.target.files || []))} />
          <p className="muted-small">{files.length ? `${files.length} file selezionati${(uploadKind === "bundle" || files.length > 1) && form.bundle_name ? ` nel fascicolo "${form.bundle_name}"` : ""}.` : "Nessun file selezionato."}</p>
          <button className="primary-button" type="submit">Carica nel repository</button>
          {error ? <p className="error-text">{error}</p> : null}
        </form>
      </Panel>

      <Panel title="Archivio personale" copy="Documenti, immagini e fascicoli caricati nel tuo spazio applicativo utenti.">
        <div className="filter-tags">
          <button type="button" className={archiveKindFilter === "all" ? "filter-pill active" : "filter-pill"} onClick={() => setArchiveKindFilter("all")}>Tutti</button>
          <button type="button" className={archiveKindFilter === "single" ? "filter-pill active" : "filter-pill"} onClick={() => setArchiveKindFilter("single")}>Documenti singoli</button>
          <button type="button" className={archiveKindFilter === "bundle" ? "filter-pill active" : "filter-pill"} onClick={() => setArchiveKindFilter("bundle")}>Fascicoli</button>
        </div>
        <div className="list-stack">
          {bundleGroups.map((bundle) => (
            <details key={bundle.bundle_key} className="doc-card bundle-card" open={archiveKindFilter === "bundle"}>
              <summary className="bundle-summary">
                <div className="doc-main compact">
                  <div className="doc-copy">
                    <h3>{bundle.bundle_name}</h3>
                    <p>{bundle.file_count} file | {bundle.total_size_kb.toFixed(1)} KB | {bundle.visibility === "public" ? "Pubblico" : "Solo Hub"}</p>
                    <code>Fascicolo multi-file</code>
                  </div>
                </div>
              </summary>
              <div className="bundle-files-list">
                {bundle.items.map((item) => (
                  <article key={item.id} className="bundle-file-row">
                    <div>
                      <strong>{item.file_name}</strong>
                      <p className="muted-small">{item.file_family || "other"} | {item.size_kb} KB | {item.analysis_mode}</p>
                    </div>
                    <div className="doc-actions horizontal">
                      <button className="secondary-button icon-button" type="button" onClick={() => showPreview(item.id)}><Icon name="eye" /><span>Anteprima</span></button>
                      <a className="secondary-button icon-button" href={`/api/portal/documents/${item.id}/download?requester_user_id=${session.id}&requester_role=user`}><Icon name="download" /><span>Download</span></a>
                      <button className="secondary-button icon-button danger" type="button" onClick={() => removeDocument(item.id)}><Icon name="trash" /><span>Elimina</span></button>
                    </div>
                  </article>
                ))}
              </div>
            </details>
          ))}
          {singleDocuments.map((item) => (
            <article key={item.id} className="doc-card">
              <div className="doc-main compact">
                <div className="doc-copy">
                  <h3>{item.title}</h3>
                  <p>{item.file_name} | {item.size_kb} KB | {item.visibility === "public" ? "Pubblico" : "Solo Hub"}</p>
                  <code>{item.category} | {item.analysis_mode}</code>
                  {item.bundle_name ? <p className="muted-small">Fascicolo: {item.bundle_name}</p> : null}
                  <p className="muted-small">Tipo file: {item.file_family || "other"} | Origine: {item.is_bundle_item ? "Elemento di fascicolo" : "Documento singolo"}</p>
                  <p className="muted-small">
                    {item.access_right === "open_access" ? "Open Access" : item.access_right === "embargoed" ? `Embargo fino al ${item.embargo_until || "non indicato"}` : "Uso interno / solo Hub"}
                    {item.license_name ? ` | Licenza: ${item.license_name === "Altro" ? item.custom_license : item.license_name}` : ""}
                    {item.rights_holder ? ` | Diritti: ${item.rights_holder}` : ""}
                  </p>
                </div>
              </div>
              <div className="doc-actions horizontal">
                <button className="secondary-button icon-button" type="button" onClick={() => showPreview(item.id)}><Icon name="eye" /><span>Anteprima</span></button>
                <a className="secondary-button icon-button" href={`/api/portal/documents/${item.id}/download?requester_user_id=${session.id}&requester_role=user`}><Icon name="download" /><span>Download</span></a>
                <button className="secondary-button icon-button danger" type="button" onClick={() => removeDocument(item.id)}><Icon name="trash" /><span>Elimina</span></button>
              </div>
            </article>
          ))}
        </div>
        {preview ? <pre className="preview-box">{preview}</pre> : null}
      </Panel>
    </>
  );
}

function defaultQuestion(type = "text") {
  const settingsByType = {
    text: {
      placeholder: "",
      max_length: "",
    },
    textarea: {
      placeholder: "",
      max_length: "",
      max_words: "",
      rows: 4,
    },
    single_choice: {
      allow_other: false,
    },
    multi_choice: {
      allow_other: false,
      min_selected: "",
      max_selected: "",
    },
    likert: {
      scale_min: 1,
      scale_max: 5,
      left_label: "Per niente d'accordo",
      right_label: "Completamente d'accordo",
    },
    rating: {
      scale_min: 1,
      scale_max: 5,
      left_label: "Valore minimo",
      right_label: "Valore massimo",
    },
    file: {
      file_type_policy: "any",
      custom_accept: "",
      max_files: 1,
      max_size_mb: 10,
    },
  };
  return {
    id: `q_${Math.random().toString(36).slice(2, 8)}`,
    prompt: "",
    help_text: "",
    question_type: type,
    required: false,
    options: type === "single_choice" || type === "multi_choice" ? ["Opzione 1", "Opzione 2"] : [],
    settings: settingsByType[type] || settingsByType.text,
  };
}

const QUESTION_TYPE_OPTIONS = [
  { value: "text", label: "Testo breve" },
  { value: "textarea", label: "Testo libero" },
  { value: "single_choice", label: "Scelta singola" },
  { value: "multi_choice", label: "Scelta multipla" },
  { value: "likert", label: "Likert" },
  { value: "rating", label: "Valutazione numerica" },
  { value: "file", label: "Caricamento file" },
];

const FILE_TYPE_POLICIES = [
  { value: "any", label: "Tutti i file", accept: "" },
  { value: "documents", label: "Documenti testuali", accept: ".pdf,.doc,.docx,.odt,.rtf,.txt" },
  { value: "pdf", label: "Solo PDF", accept: ".pdf" },
  { value: "images", label: "Immagini", accept: ".png,.jpg,.jpeg,.gif,.bmp,.webp,.svg" },
  { value: "spreadsheets", label: "Fogli di calcolo", accept: ".xls,.xlsx,.csv,.ods" },
  { value: "presentations", label: "Presentazioni", accept: ".ppt,.pptx,.odp" },
  { value: "archives", label: "Archivi compressi", accept: ".zip,.rar,.7z" },
];

function normalizeQuestion(question = {}) {
  const base = defaultQuestion(question.question_type || "text");
  return {
    ...base,
    ...question,
    options:
      question.question_type === "single_choice" || question.question_type === "multi_choice"
        ? Array.isArray(question.options) && question.options.length
          ? question.options
          : base.options
        : [],
    settings: {
      ...base.settings,
      ...(question.settings || {}),
    },
  };
}

function normalizeQuestionnaire(questionnaire = null) {
  if (!questionnaire) {
    return questionnaire;
  }
  return {
    ...questionnaire,
    max_user_submissions: Number(questionnaire.max_user_submissions ?? 1),
    max_completed_submission_edits: Number(questionnaire.max_completed_submission_edits ?? 0),
    allow_user_edit_submission: questionnaire.allow_user_edit_submission !== false,
    allow_multiple_submissions: Boolean(questionnaire.allow_multiple_submissions),
    sections: (questionnaire.sections || []).map((section) => ({
      ...section,
      questions: (section.questions || []).map((question) => normalizeQuestion(question)),
    })),
  };
}

function questionTypeDescription(type) {
  const descriptions = {
    text: "Risposta breve in una riga, utile per nomi, codici, titoli o input sintetici.",
    textarea: "Risposta estesa con limiti di caratteri o parole, adatta a commenti e descrizioni.",
    single_choice: "Una sola opzione selezionabile da un elenco predefinito.",
    multi_choice: "Più opzioni selezionabili con limiti minimo/massimo facoltativi.",
    likert: "Scala di accordo o percezione con ancore testuali agli estremi.",
    rating: "Valutazione numerica su intervallo configurabile, per esempio da 1 a 10.",
    file: "Caricamento allegati con limiti su tipo file, numero massimo e dimensione per file.",
  };
  return descriptions[type] || "";
}

function questionTypeBuilderTips(type) {
  const tips = {
    text: "Mostra subito se il campo ha un placeholder o un limite di caratteri.",
    textarea: "Rendi visibili i limiti di caratteri o parole per evitare risposte troppo lunghe.",
    single_choice: "Le opzioni devono essere mutuamente esclusive e leggibili senza ambiguita.",
    multi_choice: "Se ci sono limiti minimo o massimo, dichiarali chiaramente vicino alla domanda.",
    likert: "Best practice survey: mostra sempre estremi della scala e ampiezza numerica, per esempio 1-10.",
    rating: "Specifica cosa significa il minimo e cosa significa il massimo della valutazione.",
    file: "Mostra tipi file consentiti, numero massimo di allegati e dimensione massima per file.",
  };
  return tips[type] || "";
}

function QuestionOptionsEditor({ options = [], onChange }) {
  const safeOptions = Array.isArray(options) && options.length ? options : ["Opzione 1", "Opzione 2"];

  function updateOption(index, value) {
    onChange(
      safeOptions.map((item, currentIndex) => (currentIndex === index ? value : item)),
    );
  }

  function addOption() {
    onChange([...safeOptions, `Opzione ${safeOptions.length + 1}`]);
  }

  function removeOption(index) {
    const nextOptions = safeOptions.filter((_, currentIndex) => currentIndex !== index);
    onChange(nextOptions.length ? nextOptions : ["Opzione 1"]);
  }

  return (
    <div className="options-editor">
      <div className="options-editor-head">
        <strong>Opzioni risposta</strong>
        <button className="secondary-button" type="button" onClick={addOption}>Aggiungi opzione</button>
      </div>
      <div className="options-editor-list">
        {safeOptions.map((item, index) => (
          <div key={`option-${index}`} className="options-editor-row">
            <span className="token">{index + 1}</span>
            <input value={item} onChange={(event) => updateOption(index, event.target.value)} placeholder={`Opzione ${index + 1}`} />
            <button className="secondary-button" type="button" onClick={() => removeOption(index)}>Rimuovi</button>
          </div>
        ))}
      </div>
    </div>
  );
}

function summarizeQuestionConfig(question) {
  const settings = question.settings || {};
  if (question.question_type === "text") {
    return [
      settings.placeholder ? `Placeholder: ${settings.placeholder}` : "Campo a risposta breve",
      settings.max_length ? `Max ${settings.max_length} caratteri` : "Nessun limite caratteri",
    ];
  }
  if (question.question_type === "textarea") {
    return [
      settings.max_length ? `Max ${settings.max_length} caratteri` : "Lunghezza libera",
      settings.max_words ? `Max ${settings.max_words} parole` : "Nessun limite parole",
      settings.rows ? `${settings.rows} righe visibili` : "4 righe visibili",
    ];
  }
  if (question.question_type === "single_choice") {
    return [
      `${(question.options || []).length} opzioni`,
      settings.allow_other ? 'Include opzione "Altro"' : 'Nessuna opzione "Altro"',
    ];
  }
  if (question.question_type === "multi_choice") {
    return [
      `${(question.options || []).length} opzioni`,
      settings.min_selected ? `Min ${settings.min_selected} selezioni` : "Nessun minimo",
      settings.max_selected ? `Max ${settings.max_selected} selezioni` : "Nessun massimo",
    ];
  }
  if (question.question_type === "likert") {
    return [
      `Scala ${settings.scale_min || 1}-${settings.scale_max || 5}`,
      `Estremo sinistro: ${settings.left_label || "Minimo"}`,
      `Estremo destro: ${settings.right_label || "Massimo"}`,
    ];
  }
  if (question.question_type === "rating") {
    return [
      `Valutazione ${settings.scale_min || 1}-${settings.scale_max || 5}`,
      `Minimo: ${settings.left_label || "Valore minimo"}`,
      `Massimo: ${settings.right_label || "Valore massimo"}`,
    ];
  }
  if (question.question_type === "file") {
    const policy = FILE_TYPE_POLICIES.find((item) => item.value === settings.file_type_policy);
    return [
      `Tipi: ${policy?.label || "Tutti i file"}`,
      `Max ${settings.max_files || 1} file`,
      `Max ${settings.max_size_mb || 10} MB per file`,
    ];
  }
  return [];
}

function defaultSection() {
  return {
    id: `s_${Math.random().toString(36).slice(2, 8)}`,
    title: "",
    description: "",
    questions: [defaultQuestion("text")],
  };
}

function HubQuestionnairesPage() {
  const [items, setItems] = useState([]);
  const [selectedId, setSelectedId] = useState("");
  const [builder, setBuilder] = useState({
    id: null,
    title: "",
    description: "",
    status: "draft",
    max_user_submissions: 1,
    max_completed_submission_edits: 0,
    sections: [defaultSection()],
  });
  const [stats, setStats] = useState(null);
  const [previewMode, setPreviewMode] = useState(false);
  const [successMessage, setSuccessMessage] = useState("");
  const [error, setError] = useState("");
  const [aiSuggestionFocus, setAiSuggestionFocus] = useState("");
  const [aiSuggestions, setAiSuggestions] = useState([]);
  const [aiDetectedGaps, setAiDetectedGaps] = useState([]);
  const [aiEmergingTopics, setAiEmergingTopics] = useState([]);
  const [aiBusy, setAiBusy] = useState(false);
  const selectedQuestionnaireMeta = useMemo(
    () => items.find((item) => String(item.id) === String(selectedId)) || null,
    [items, selectedId],
  );
  const submissionLimitOptions = [
    { value: 1, label: "1 invio" },
    { value: 2, label: "2 invii" },
    { value: 3, label: "3 invii" },
    { value: -1, label: "Illimitato" },
  ];
  const editLimitOptions = [
    { value: 0, label: "Nessuna modifica" },
    { value: 1, label: "1 modifica" },
    { value: 2, label: "2 modifiche" },
    { value: 3, label: "3 modifiche" },
    { value: -1, label: "Illimitato" },
  ];

  function updateQuestion(sectionId, questionId, transform) {
    setBuilder((current) => ({
      ...current,
      sections: current.sections.map((section) =>
        section.id === sectionId
          ? {
              ...section,
              questions: section.questions.map((question) =>
                question.id === questionId ? transform(normalizeQuestion(question)) : normalizeQuestion(question),
              ),
            }
          : section,
      ),
    }));
  }

  function changeQuestionType(sectionId, questionId, nextType) {
    updateQuestion(sectionId, questionId, (question) => {
      const nextQuestion = defaultQuestion(nextType);
      return {
        ...question,
        question_type: nextType,
        options: nextQuestion.options,
        settings: nextQuestion.settings,
      };
    });
  }

  function removeQuestion(sectionId, questionId) {
    setBuilder((current) => ({
      ...current,
      sections: current.sections.map((section) => {
        if (section.id !== sectionId) {
          return section;
        }
        return {
          ...section,
          questions: section.questions.filter((question) => question.id !== questionId),
        };
      }),
    }));
  }

  async function loadQuestionnaires(nextSelectedId = "") {
    const data = await api("/api/questionnaires?requester_role=hub");
    const nextItems = data.items || [];
    setItems(nextItems);
    setAiSuggestions([]);
    setAiDetectedGaps([]);
    setAiEmergingTopics([]);
    const targetId = nextSelectedId || selectedId || nextItems[0]?.id || "";
    if (targetId) {
      const detail = await api(`/api/questionnaires/${targetId}`);
      setBuilder(normalizeQuestionnaire(detail.item) || {
        id: null,
        title: "",
        description: "",
        status: "draft",
        max_user_submissions: 1,
        max_completed_submission_edits: 0,
        sections: [defaultSection()],
      });
      setSelectedId(String(targetId));
      const statsData = await api(`/api/questionnaires/${targetId}/stats`).catch(() => ({ item: null }));
      setStats(statsData.item || null);
    } else {
      setSelectedId("");
      setBuilder({
        id: null,
        title: "",
        description: "",
        status: "draft",
        max_user_submissions: 1,
        max_completed_submission_edits: 0,
        sections: [defaultSection()],
      });
      setStats(null);
    }
  }

  useEffect(() => {
    loadQuestionnaires().catch((err) => setError(err.message));
  }, []);

  function showBuilderSuccess(message) {
    setSuccessMessage(message);
    notifyApp(message);
    window.setTimeout(() => {
      setSuccessMessage((current) => (current === message ? "" : current));
    }, 3200);
  }

  function startNewQuestionnaire() {
    setSelectedId("");
    setStats(null);
    setPreviewMode(false);
    setError("");
    setAiSuggestions([]);
    setAiDetectedGaps([]);
    setAiEmergingTopics([]);
    setBuilder({
      id: null,
      title: "",
      description: "",
      status: "draft",
      max_user_submissions: 1,
      max_completed_submission_edits: 0,
      sections: [defaultSection()],
    });
  }

  async function saveQuestionnaire(statusOverride = null) {
    setError("");
    const payload = { ...builder, status: statusOverride || builder.status };
    const data = await api("/api/questionnaires", { method: "POST", json: payload });
    await loadQuestionnaires(data.item?.id ? String(data.item.id) : "");
    showBuilderSuccess(statusOverride === "published" ? "Questionario salvato e pubblicato" : "Questionario salvato correttamente");
    return data.item || null;
  }

  async function publishQuestionnaire() {
    if (!builder.id) {
      await saveQuestionnaire("published");
      return;
    }
    await api(`/api/questionnaires/${builder.id}/publish`, { method: "POST" });
    await loadQuestionnaires(String(builder.id));
    showBuilderSuccess("Questionario pubblicato correttamente");
  }

  async function deleteQuestionnaire() {
    if (!builder.id) return;
    await api(`/api/questionnaires/${builder.id}`, { method: "DELETE" });
    startNewQuestionnaire();
    await loadQuestionnaires();
    showBuilderSuccess("Questionario eliminato correttamente");
  }

  async function uploadSupportDocuments(fileList) {
    const selectedFiles = Array.from(fileList || []);
    if (!selectedFiles.length) {
      return;
    }
    let questionnaireId = builder.id;
    if (!questionnaireId) {
      const saved = await saveQuestionnaire("draft");
      questionnaireId = saved?.id || null;
    }
    if (!questionnaireId) {
      setError("Salva prima il questionario per allegare documenti di supporto.");
      return;
    }
    const body = new FormData();
    selectedFiles.forEach((file) => body.append("support_document", file));
    await api(`/api/questionnaires/${questionnaireId}/support-documents`, { method: "POST", body });
    await loadQuestionnaires(String(questionnaireId));
  }

  async function generateAiSuggestions() {
    setError("");
    setAiBusy(true);
    setAiSuggestions([]);
    setAiDetectedGaps([]);
    setAiEmergingTopics([]);
    try {
      const data = await api("/api/questionnaires/ai-suggestions", {
        method: "POST",
        json: {
          questionnaire: builder,
          focus_prompt: aiSuggestionFocus,
        },
        timeout_ms: 30000,
      });
      const item = data.item || {};
      setAiSuggestions(item.suggestions || []);
      setAiDetectedGaps(item.detected_gaps || []);
      setAiEmergingTopics(item.emerging_topics || []);
      notifyApp("Suggerimenti AI generati per il questionario.", "success");
    } catch (err) {
      setError(err.message || "Impossibile generare suggerimenti AI.");
    } finally {
      setAiBusy(false);
    }
  }

  async function removeSupportDocument(documentId) {
    if (!builder.id) {
      return;
    }
    await api(`/api/questionnaires/${builder.id}/support-documents/${documentId}`, { method: "DELETE" });
    await loadQuestionnaires(String(builder.id));
  }

  return (
    <>
      <Hero kicker="Questionari" title={"Builder <span>Hub</span>"} subtitle="Crea questionari strutturati con sezioni, domande e allegati caricabili dagli utenti." description="La prima versione copre bozza, pubblicazione, anteprima utente, export CSV e statistiche semplici sulle risposte." cardTitle="Operazioni disponibili" cardCopy="Il questionario viene salvato in un DB separato, mentre gli allegati caricati dagli utenti entrano nella Libreria Hub come documenti questionario." items={["Sezioni e domande", "Pubblica o bozza", "Export risposte e keyword"]} />
      <div className="history-layout">
        <Panel title="Builder questionario" copy="Crea o modifica questionari disponibili agli utenti del portale.">
          {successMessage ? <p className="status-text">{successMessage}</p> : null}
          <div className="builder-toolbar-grid">
            <div className="builder-toolbar-card builder-toolbar-card-local">
              <div className="builder-toolbar-copy">
                <strong>Questionario in costruzione</strong>
                <p>Questi comandi agiscono sul questionario aperto nel builder.</p>
              </div>
              <div className="doc-actions horizontal builder-toolbar-actions">
                <button className="secondary-button" type="button" onClick={() => { setPreviewMode((current) => !current); }}>{previewMode ? "Torna al builder" : "Anteprima utente"}</button>
                <button className="primary-button" type="button" onClick={() => saveQuestionnaire()}>Salva</button>
                <button className="primary-button" type="button" onClick={publishQuestionnaire}>Pubblica</button>
                {builder.id ? <button className="secondary-button" type="button" onClick={deleteQuestionnaire}>Elimina</button> : null}
              </div>
            </div>
            <div className="builder-toolbar-card builder-toolbar-card-global">
              <div className="builder-toolbar-copy">
                <strong>Comandi generali</strong>
                <p>Azioni trasversali per creare un nuovo questionario.</p>
              </div>
              <div className="doc-actions horizontal builder-toolbar-actions">
                <button className="secondary-button" type="button" onClick={startNewQuestionnaire}>Nuovo questionario</button>
                <button className="secondary-button" type="button" onClick={() => generateAiSuggestions()} disabled={aiBusy}>
                  {aiBusy ? "Analisi AI..." : "Suggerisci approfondimenti con AI"}
                </button>
              </div>
            </div>
          </div>
          <div className="builder-selected-banner">
            <strong>Questionario selezionato</strong>
            <span>{(selectedQuestionnaireMeta?.title || builder.title || "Nuovo questionario non ancora salvato").toUpperCase()}</span>
          </div>
          <div className="feed-card">
            <div className="stack-form">
              <strong>Regole di compilazione</strong>
              <label className="field-inline">
                <span>Numero massimo di invii dell'utente</span>
                <select
                  value={String(builder.max_user_submissions)}
                  onChange={(event) => setBuilder((current) => ({ ...current, max_user_submissions: Number(event.target.value) }))}
                >
                  {submissionLimitOptions.map((option) => (
                    <option key={`sub-limit-${option.value}`} value={option.value}>{option.label}</option>
                  ))}
                </select>
              </label>
              <label className="field-inline">
                <span>Numero massimo di modifiche dopo il completamento</span>
                <select
                  value={String(builder.max_completed_submission_edits)}
                  onChange={(event) => setBuilder((current) => ({ ...current, max_completed_submission_edits: Number(event.target.value) }))}
                >
                  {editLimitOptions.map((option) => (
                    <option key={`edit-limit-${option.value}`} value={option.value}>{option.label}</option>
                  ))}
                </select>
              </label>
            </div>
          </div>
          {!previewMode ? (
            <div className="stack-form">
              {!selectedQuestionnaireMeta ? (
                <div className="feed-card builder-metadata-card">
                  <div className="stack-form">
                    <strong>Dati del questionario</strong>
                    <label className="field-inline">
                      <span>Titolo questionario</span>
                      <input value={builder.title} onChange={(event) => setBuilder((current) => ({ ...current, title: event.target.value }))} placeholder="Inserisci il titolo del questionario" />
                    </label>
                    <label className="field-inline">
                      <span>Descrizione</span>
                      <textarea rows={3} value={builder.description} onChange={(event) => setBuilder((current) => ({ ...current, description: event.target.value }))} placeholder="Descrivi scopo e contesto del questionario" />
                    </label>
                  </div>
                </div>
              ) : null}
              <div className="feed-card">
                <div className="stack-form">
                  <strong>Approfondimenti AI opzionali</strong>
                  <label className="field-inline">
                    <span>Focus opzionale</span>
                    <input value={aiSuggestionFocus} onChange={(event) => setAiSuggestionFocus(event.target.value)} placeholder="Es. gap competenze, incoerenze, fabbisogni emergenti" />
                  </label>
                  <p className="muted-small">Il sistema propone solo estensioni opzionali tracciate rispetto alle domande esistenti: non modifica il questionario automaticamente.</p>
                  {aiBusy ? <p className="muted-small">Sto generando i suggerimenti AI per il questionario corrente.</p> : null}
                  {!aiBusy && !aiSuggestions.length && error ? <p className="error-text">I suggerimenti AI non sono disponibili: {error}</p> : null}
                  {aiDetectedGaps.length ? <p className="muted-small">Gap rilevati: {aiDetectedGaps.join(" | ")}</p> : null}
                  {aiEmergingTopics.length ? <p className="muted-small">Temi emergenti: {aiEmergingTopics.join(", ")}</p> : null}
                </div>
              </div>
              {aiSuggestions.length ? (
                <div className="feed-card">
                  <div className="feed-card-head">
                    <div>
                      <h3>Suggerimenti AI</h3>
                      <p>Domande opzionali collegate al questionario corrente, utili per hub, bisogni e competenze.</p>
                    </div>
                  </div>
                  <div className="list-stack compact-list">
                    {aiSuggestions.map((item) => (
                      <article key={item.suggested_question_id} className="comment-item">
                        <strong>{item.prompt}</strong>
                        <p>{item.rationale}</p>
                        <small>
                          {item.section_title || "Sezione suggerita"}
                          {item.source_question_id ? ` | traccia: ${item.source_question_id}` : ""}
                          {item.theme ? ` | tema: ${item.theme}` : ""}
                        </small>
                      </article>
                    ))}
                  </div>
                </div>
              ) : null}
              <div className="feed-card">
                <div className="doc-actions horizontal">
                  <strong>Documenti di supporto per la compilazione</strong>
                  <label className="secondary-button" htmlFor="questionnaire-support-upload">Aggiungi documenti</label>
                  <input
                    id="questionnaire-support-upload"
                    type="file"
                    multiple
                    hidden
                    onChange={(event) => {
                      uploadSupportDocuments(event.target.files).catch((err) => setError(err.message));
                      event.target.value = "";
                    }}
                  />
                </div>
                <p className="muted-small">Questi file saranno visibili agli utenti sotto l'elenco dei questionari disponibili.</p>
                <div className="list-stack compact-list">
                  {(builder.support_documents || []).length ? (
                    builder.support_documents.map((document) => (
                      <article key={document.id} className="feed-card compact">
                        <div className="feed-card-head">
                          <div>
                            <h3>{document.file_name}</h3>
                            <p>{document.size_kb} KB</p>
                          </div>
                          <div className="doc-actions horizontal">
                            <a className="secondary-button" href={`/api/questionnaires/${builder.id}/support-documents/${document.id}/download`}>Download</a>
                            <button className="secondary-button" type="button" onClick={() => removeSupportDocument(document.id).catch((err) => setError(err.message))}>Elimina</button>
                          </div>
                        </div>
                      </article>
                    ))
                  ) : (
                    <p className="muted-small">Nessun documento di supporto collegato a questo questionario.</p>
                  )}
                </div>
              </div>
              {builder.sections.map((section, sectionIndex) => (
                <div key={section.id} className="feed-card builder-section-card">
                  <div className="section-builder-head">
                    <strong>Sezione {sectionIndex + 1}</strong>
                    <p className="muted-small">I controlli qui sotto agiscono solo sulla sezione corrente.</p>
                  </div>
                  <div className="stack-form">
                    <input placeholder="Titolo sezione" value={section.title} onChange={(event) => setBuilder((current) => ({ ...current, sections: current.sections.map((item) => item.id === section.id ? { ...item, title: event.target.value } : item) }))} />
                    <textarea rows={2} placeholder="Descrizione sezione" value={section.description} onChange={(event) => setBuilder((current) => ({ ...current, sections: current.sections.map((item) => item.id === section.id ? { ...item, description: event.target.value } : item) }))} />
                    <div className="doc-actions horizontal section-toolbar">
                      <button className="secondary-button" type="button" onClick={() => setBuilder((current) => ({ ...current, sections: current.sections.filter((item) => item.id !== section.id) || [defaultSection()] }))}>Rimuovi sezione</button>
                    </div>
                    {section.questions.map((rawQuestion) => {
                      const question = normalizeQuestion(rawQuestion);
                      return (
                      <div key={question.id} className="comment-item builder-question-card">
                        <div className="split-grid question-header-grid">
                          <input placeholder="Testo domanda" value={question.prompt} onChange={(event) => updateQuestion(section.id, question.id, (currentQuestion) => ({ ...currentQuestion, prompt: event.target.value }))} />
                          <div className="question-type-control">
                            <select className="builder-question-type-select" value={question.question_type} onChange={(event) => changeQuestionType(section.id, question.id, event.target.value)}>
                              {QUESTION_TYPE_OPTIONS.map((item) => (
                                <option key={item.value} value={item.value}>
                                  {item.label}
                                </option>
                              ))}
                            </select>
                            <button
                              className="icon-button danger"
                              type="button"
                              title="Elimina domanda"
                              aria-label="Elimina domanda"
                              onClick={() => removeQuestion(section.id, question.id)}
                            >
                              <Icon name="trash" />
                            </button>
                          </div>
                        </div>
                        <InfoHint label="Tipo domanda" description={questionTypeDescription(question.question_type)} />
                        <p className="muted-small">{questionTypeBuilderTips(question.question_type)}</p>
                        <div className="token-list question-config-chips">
                          {summarizeQuestionConfig(question).map((item) => (
                            <span key={`${question.id}-${item}`} className="token">{item}</span>
                          ))}
                        </div>
                        <textarea rows={2} placeholder="Testo di supporto" value={question.help_text} onChange={(event) => updateQuestion(section.id, question.id, (currentQuestion) => ({ ...currentQuestion, help_text: event.target.value }))} />
                        <div className="split-grid">
                          <label className="checkbox-row"><input type="checkbox" checked={Boolean(question.required)} onChange={(event) => updateQuestion(section.id, question.id, (currentQuestion) => ({ ...currentQuestion, required: event.target.checked }))} /><span>Obbligatoria</span></label>
                          <div />
                        </div>
                        {(question.question_type === "text" || question.question_type === "textarea") ? (
                          <>
                            <div className="split-grid">
                              <input placeholder="Placeholder campo" value={question.settings?.placeholder || ""} onChange={(event) => updateQuestion(section.id, question.id, (currentQuestion) => ({ ...currentQuestion, settings: { ...currentQuestion.settings, placeholder: event.target.value } }))} />
                              <input placeholder="Max caratteri" value={question.settings?.max_length || ""} onChange={(event) => updateQuestion(section.id, question.id, (currentQuestion) => ({ ...currentQuestion, settings: { ...currentQuestion.settings, max_length: event.target.value } }))} />
                            </div>
                            {question.question_type === "textarea" ? (
                              <div className="split-grid">
                                <input placeholder="Max parole" value={question.settings?.max_words || ""} onChange={(event) => updateQuestion(section.id, question.id, (currentQuestion) => ({ ...currentQuestion, settings: { ...currentQuestion.settings, max_words: event.target.value } }))} />
                                <input placeholder="Righe visibili" value={question.settings?.rows || ""} onChange={(event) => updateQuestion(section.id, question.id, (currentQuestion) => ({ ...currentQuestion, settings: { ...currentQuestion.settings, rows: event.target.value } }))} />
                              </div>
                            ) : null}
                          </>
                        ) : null}
                        {(question.question_type === "single_choice" || question.question_type === "multi_choice") ? (
                          <>
                            <QuestionOptionsEditor
                              options={question.options || []}
                              onChange={(nextOptions) =>
                                updateQuestion(section.id, question.id, (currentQuestion) => ({
                                  ...currentQuestion,
                                  options: nextOptions,
                                }))
                              }
                            />
                            <div className="split-grid">
                              <label className="checkbox-row"><input type="checkbox" checked={Boolean(question.settings?.allow_other)} onChange={(event) => updateQuestion(section.id, question.id, (currentQuestion) => ({ ...currentQuestion, settings: { ...currentQuestion.settings, allow_other: event.target.checked } }))} /><span>Consenti risposta "Altro"</span></label>
                              {question.question_type === "multi_choice" ? (
                                <div className="split-grid">
                                  <input placeholder="Min selezioni" value={question.settings?.min_selected || ""} onChange={(event) => updateQuestion(section.id, question.id, (currentQuestion) => ({ ...currentQuestion, settings: { ...currentQuestion.settings, min_selected: event.target.value } }))} />
                                  <input placeholder="Max selezioni" value={question.settings?.max_selected || ""} onChange={(event) => updateQuestion(section.id, question.id, (currentQuestion) => ({ ...currentQuestion, settings: { ...currentQuestion.settings, max_selected: event.target.value } }))} />
                                </div>
                              ) : null}
                            </div>
                          </>
                        ) : null}
                        {question.question_type === "likert" ? (
                          <>
                            <div className="split-grid">
                              <input placeholder="Etichetta minima" value={question.settings?.left_label || ""} onChange={(event) => updateQuestion(section.id, question.id, (currentQuestion) => ({ ...currentQuestion, settings: { ...currentQuestion.settings, left_label: event.target.value } }))} />
                              <input placeholder="Etichetta massima" value={question.settings?.right_label || ""} onChange={(event) => updateQuestion(section.id, question.id, (currentQuestion) => ({ ...currentQuestion, settings: { ...currentQuestion.settings, right_label: event.target.value } }))} />
                            </div>
                            <div className="split-grid">
                              <input placeholder="Valore minimo scala" value={question.settings?.scale_min || ""} onChange={(event) => updateQuestion(section.id, question.id, (currentQuestion) => ({ ...currentQuestion, settings: { ...currentQuestion.settings, scale_min: event.target.value } }))} />
                              <input placeholder="Valore massimo scala" value={question.settings?.scale_max || ""} onChange={(event) => updateQuestion(section.id, question.id, (currentQuestion) => ({ ...currentQuestion, settings: { ...currentQuestion.settings, scale_max: event.target.value } }))} />
                            </div>
                          </>
                        ) : null}
                        {question.question_type === "rating" ? (
                          <>
                            <div className="split-grid">
                              <input placeholder="Valore minimo" value={question.settings?.scale_min || ""} onChange={(event) => updateQuestion(section.id, question.id, (currentQuestion) => ({ ...currentQuestion, settings: { ...currentQuestion.settings, scale_min: event.target.value } }))} />
                              <input placeholder="Valore massimo" value={question.settings?.scale_max || ""} onChange={(event) => updateQuestion(section.id, question.id, (currentQuestion) => ({ ...currentQuestion, settings: { ...currentQuestion.settings, scale_max: event.target.value } }))} />
                            </div>
                            <div className="split-grid">
                              <input placeholder="Etichetta minima" value={question.settings?.left_label || ""} onChange={(event) => updateQuestion(section.id, question.id, (currentQuestion) => ({ ...currentQuestion, settings: { ...currentQuestion.settings, left_label: event.target.value } }))} />
                              <input placeholder="Etichetta massima" value={question.settings?.right_label || ""} onChange={(event) => updateQuestion(section.id, question.id, (currentQuestion) => ({ ...currentQuestion, settings: { ...currentQuestion.settings, right_label: event.target.value } }))} />
                            </div>
                          </>
                        ) : null}
                        {question.question_type === "file" ? (
                          <>
                            <div className="split-grid">
                              <select value={question.settings?.file_type_policy || "any"} onChange={(event) => updateQuestion(section.id, question.id, (currentQuestion) => ({ ...currentQuestion, settings: { ...currentQuestion.settings, file_type_policy: event.target.value } }))}>
                                {FILE_TYPE_POLICIES.map((item) => (
                                  <option key={item.value} value={item.value}>
                                    {item.label}
                                  </option>
                                ))}
                              </select>
                              <div />
                            </div>
                            <input placeholder="Numero massimo file" value={question.settings?.max_files || ""} onChange={(event) => updateQuestion(section.id, question.id, (currentQuestion) => ({ ...currentQuestion, settings: { ...currentQuestion.settings, max_files: event.target.value } }))} />
                          </>
                        ) : null}
                      </div>
                    )})}
                    <button className="secondary-button" type="button" onClick={() => setBuilder((current) => ({ ...current, sections: current.sections.map((item) => item.id === section.id ? { ...item, questions: [...item.questions, defaultQuestion("text")] } : item) }))}>Aggiungi domanda</button>
                  </div>
                </div>
              ))}
              <button className="secondary-button" type="button" onClick={() => setBuilder((current) => ({ ...current, sections: [...current.sections, defaultSection()] }))}>Aggiungi sezione</button>
            </div>
          ) : (
            <QuestionnairePreview questionnaire={builder} />
          )}
          {error ? <p className="error-text">{error}</p> : null}
        </Panel>
        <ConversationHistoryRail
          title="Questionari"
          subtitle="Bozze e questionari pubblicati."
          items={items.map((item) => ({ id: String(item.id), role: item.status === "published" ? "assistant" : "user", title: String(item.title || "").toUpperCase(), content: item.description || "Nessuna descrizione", meta: item.status }))}
          emptyCopy="Nessun questionario disponibile."
          selectedId={selectedId}
          renderItemActions={(item) => {
            const rawItem = items.find((entry) => String(entry.id) === String(item.id));
            if (!rawItem || rawItem.status !== "published") {
              return null;
            }
            return (
              <a
                className="history-item-action"
                href={`/api/questionnaires/${item.id}/responses/export`}
                title="Scarica risposte di questo questionario"
                aria-label="Scarica risposte di questo questionario"
                onClick={(event) => event.stopPropagation()}
              >
                <Icon name="download" />
              </a>
            );
          }}
          onSelect={(id) => {
            api(`/api/questionnaires/${id}`).then((data) => {
              setBuilder(normalizeQuestionnaire(data.item));
              setSelectedId(String(id));
            }).catch((err) => setError(err.message));
            api(`/api/questionnaires/${id}/stats`).then((data) => setStats(data.item || null)).catch(() => setStats(null));
          }}
        />
      </div>
      {stats ? (
        <Panel title="Statistiche" copy="Indicatori rapidi del questionario selezionato.">
          <div className="feed-card-head">
            <div>
              <h3>{String(stats.title || selectedQuestionnaireMeta?.title || "Questionario").toUpperCase()}</h3>
              <p className="muted-small">Questionario analizzato</p>
            </div>
            {selectedId ? (
              <a className="secondary-button" href={`/api/questionnaires/${selectedId}/responses/export`}>
                Scarica risposte
              </a>
            ) : null}
          </div>
          <div className="stats-row">
            <div className="stat-chip"><strong>{stats.total_submissions}</strong><span>{stats.total_submissions === 1 ? "risposta caricata" : "risposte caricate"}</span></div>
            <div className="stat-chip"><strong>{stats.completed_submissions}</strong><span>{stats.completed_submissions === 1 ? "invio completato" : "invii completati"}</span></div>
            <div className="stat-chip"><strong>{stats.draft_submissions}</strong><span>{stats.draft_submissions === 1 ? "bozza salvata" : "bozze salvate"}</span></div>
          </div>
        </Panel>
      ) : null}
    </>
  );
}

function QuestionnairePreview({ questionnaire, answers = {}, onAnswerChange = null, fileInputs = null, disabled = false, hideHeader = false }) {
  const normalizedQuestionnaire = normalizeQuestionnaire(questionnaire);
  const getFileAccept = (question) => {
    const policy = FILE_TYPE_POLICIES.find((item) => item.value === question.settings?.file_type_policy);
    return question.settings?.custom_accept || policy?.accept || "";
  };
  return (
    <div className="stack-form">
      {!hideHeader ? <h3>{normalizedQuestionnaire?.title || "Questionario senza titolo"}</h3> : null}
      {!hideHeader && normalizedQuestionnaire?.description ? <p className="muted-small">{normalizedQuestionnaire.description}</p> : null}
      {(normalizedQuestionnaire?.sections || []).map((section, sectionIndex) => (
        <div key={section.id || sectionIndex} className="feed-card">
          <h3>{section.title || `Sezione ${sectionIndex + 1}`}</h3>
          {section.description ? <p>{section.description}</p> : null}
          <div className="stack-form">
            {(section.questions || []).map((question, questionIndex) => {
              const questionKey = String(question.id || `q_${sectionIndex}_${questionIndex}`);
              const value = answers[questionKey] ?? (question.question_type === "multi_choice" ? [] : "");
              return (
                <div key={questionKey} className="comment-item">
                  <strong>{question.prompt || `Domanda ${questionIndex + 1}`}{question.required ? " *" : ""}</strong>
                  {question.help_text ? <p className="muted-small">{question.help_text}</p> : null}
                  {question.question_type === "text" ? <input disabled={disabled} maxLength={question.settings?.max_length || undefined} placeholder={question.settings?.placeholder || ""} value={value} onChange={onAnswerChange ? (event) => onAnswerChange(questionKey, event.target.value) : undefined} /> : null}
                  {question.question_type === "textarea" ? <textarea rows={Number(question.settings?.rows || 4)} disabled={disabled} maxLength={question.settings?.max_length || undefined} placeholder={question.settings?.placeholder || ""} value={value} onChange={onAnswerChange ? (event) => onAnswerChange(questionKey, event.target.value) : undefined} /> : null}
                  {question.question_type === "single_choice" ? <select disabled={disabled} value={value} onChange={onAnswerChange ? (event) => onAnswerChange(questionKey, event.target.value) : undefined}><option value="">Seleziona</option>{(question.options || []).map((item) => <option key={item} value={item}>{item}</option>)}</select> : null}
                  {question.question_type === "multi_choice" ? <div className="stack-form">{(question.options || []).map((item) => <label key={item} className="checkbox-row"><input type="checkbox" disabled={disabled} checked={Array.isArray(value) && value.includes(item)} onChange={onAnswerChange ? (event) => onAnswerChange(questionKey, event.target.checked ? [...(Array.isArray(value) ? value : []), item] : (Array.isArray(value) ? value.filter((current) => current !== item) : [])) : undefined} /><span>{item}</span></label>)}</div> : null}
                  {question.question_type === "likert" ? (
                    <>
                      <select disabled={disabled} value={value} onChange={onAnswerChange ? (event) => onAnswerChange(questionKey, event.target.value) : undefined}>
                        <option value="">Seleziona</option>
                        {Array.from({ length: Math.max(Number(question.settings?.scale_max || 5) - Number(question.settings?.scale_min || 1) + 1, 1) }, (_, index) => Number(question.settings?.scale_min || 1) + index).map((item) => <option key={item} value={String(item)}>{item}</option>)}
                      </select>
                      <p className="muted-small">{question.settings?.left_label || "Minimo"} {"->"} {question.settings?.right_label || "Massimo"}</p>
                    </>
                  ) : null}
                  {question.question_type === "rating" ? (
                    <>
                      <input type="number" disabled={disabled} min={question.settings?.scale_min || 1} max={question.settings?.scale_max || 5} value={value} onChange={onAnswerChange ? (event) => onAnswerChange(questionKey, event.target.value) : undefined} />
                      <p className="muted-small">{question.settings?.left_label || "Minimo"} {"->"} {question.settings?.right_label || "Massimo"}</p>
                    </>
                  ) : null}
                  {question.question_type === "file" ? (
                    <>
                      <input type="file" accept={getFileAccept(question)} multiple={Number(question.settings?.max_files || 1) > 1} disabled={disabled} onChange={fileInputs ? (event) => fileInputs(questionKey, Array.from(event.target.files || [])) : undefined} />
                      <p className="muted-small">Tipi consentiti: {question.settings?.custom_accept || FILE_TYPE_POLICIES.find((item) => item.value === question.settings?.file_type_policy)?.label || "Tutti"} | Max file: {question.settings?.max_files || 1} | Max dimensione per file: {question.settings?.max_size_mb || 10} MB</p>
                    </>
                  ) : null}
                </div>
              );
            })}
          </div>
        </div>
      ))}
    </div>
  );
}

function questionnaireStatusLabel(status) {
  if (status === "completed") {
    return "Completato";
  }
  if (status === "draft") {
    return "In bozza";
  }
  return "Da completare";
}

function formatQuestionnaireLimit(value, singularLabel, pluralLabel) {
  const cleanValue = Number(value ?? 0);
  if (cleanValue < 0) {
    return "Illimitato";
  }
  if (cleanValue === 1) {
    return `1 ${singularLabel}`;
  }
  return `${cleanValue} ${pluralLabel}`;
}

function PortalQuestionnairesPage({ session }) {
  const [items, setItems] = useState([]);
  const [selectedId, setSelectedId] = useState("");
  const [questionnaire, setQuestionnaire] = useState(null);
  const [submission, setSubmission] = useState(null);
  const [answers, setAnswers] = useState({});
  const [filesByQuestion, setFilesByQuestion] = useState({});
  const [newResponseMode, setNewResponseMode] = useState(false);
  const [viewMode, setViewMode] = useState("overview");
  const [error, setError] = useState("");

  async function loadQuestionnaires(nextSelectedId = "", openDetail = false) {
    const data = await api(`/api/questionnaires?requester_role=user&requester_user_id=${session.id}`);
    const nextItems = data.items || [];
    setItems(nextItems);
    const targetId = nextSelectedId || selectedId || "";
    if (targetId) {
      const detail = await api(`/api/questionnaires/${targetId}?requester_user_id=${session.id}`);
      setQuestionnaire(normalizeQuestionnaire(detail.item) || null);
      setSubmission(detail.submission || null);
      setAnswers(detail.submission?.answers || {});
      setNewResponseMode(false);
      setSelectedId(String(targetId));
      if (openDetail) {
        setViewMode("detail");
      }
    } else {
      setQuestionnaire(null);
      setSubmission(null);
      setAnswers({});
      setNewResponseMode(false);
      setSelectedId("");
      setViewMode("overview");
    }
  }

  useEffect(() => {
    loadQuestionnaires().catch((err) => setError(err.message));
  }, [session.id]);

  async function openQuestionnaire(questionnaireId) {
    const detail = await api(`/api/questionnaires/${questionnaireId}?requester_user_id=${session.id}`);
    setQuestionnaire(normalizeQuestionnaire(detail.item) || null);
    setSubmission(detail.submission || null);
    setAnswers(detail.submission?.answers || {});
    setFilesByQuestion({});
    setNewResponseMode(false);
    setSelectedId(String(questionnaireId));
    setViewMode("detail");
  }

  const selectedQuestionnaireTitle = questionnaire?.title || items.find((item) => String(item.id) === String(selectedId))?.title || "";
  const selectedQuestionnaireListMeta = items.find((item) => String(item.id) === String(selectedId)) || null;

  const maxUserSubmissions = Number(questionnaire?.max_user_submissions ?? 1);
  const maxCompletedEdits = Number(questionnaire?.max_completed_submission_edits ?? 0);
  const submissionCount = Number(selectedQuestionnaireListMeta?.user_completed_submission_count ?? (submission?.status === "completed" ? 1 : 0));
  const canEditExistingCompleted = maxCompletedEdits < 0 || (submission?.completed_edit_count || 0) < maxCompletedEdits;
  const canSubmitMultiple = maxUserSubmissions < 0 || submissionCount < maxUserSubmissions;
  const isCompletedSubmission = submission?.status === "completed";
  const isReadOnlyCompleted = isCompletedSubmission && !newResponseMode && !canEditExistingCompleted;
  const canStartNewResponse = isCompletedSubmission && canSubmitMultiple && !newResponseMode;
  const isEditingCompletedResponse = isCompletedSubmission && !newResponseMode && canEditExistingCompleted;

  async function submitQuestionnaire(status) {
    if (!questionnaire) return;
    const body = new FormData();
    body.append("user_id", String(session.id));
    body.append("status", status);
    body.append("answers_json", JSON.stringify(answers));
    Object.entries(filesByQuestion).forEach(([questionKey, files]) => {
      (files || []).forEach((file) => body.append(`question_${questionKey}`, file));
    });
    await api(`/api/questionnaires/${questionnaire.id}/submit`, { method: "POST", body });
    await loadQuestionnaires(String(questionnaire.id), true);
    notifyApp(status === "completed" ? "Questionario completato correttamente" : "Bozza del questionario salvata correttamente");
  }

  if (viewMode === "overview") {
    return (
      <>
        <Hero kicker="Questionari" title={"Questionari <span>disponibili</span>"} subtitle="Scegli prima il questionario da aprire e verifica subito il suo stato." description="La panoramica mostra i questionari pubblicati con stato personale, limiti di invio e possibilita di modifica, prima di entrare nella compilazione." cardTitle="Anteprima questionari" cardCopy="Apri la card che ti interessa per passare alla compilazione dettagliata." items={["Stato personale", "Limiti operativi", "Apertura questionario"]} />
        <Panel title="Anteprima questionari" copy="Ogni blocco riassume lo stato del questionario per il tuo account.">
          {items.length ? (
            <div className="list-stack">
              {items.map((item) => (
                <article
                  key={item.id}
                  className="feed-card selectable"
                  role="button"
                  tabIndex={0}
                  onClick={() => openQuestionnaire(item.id).catch((err) => setError(err.message))}
                  onKeyDown={(event) => {
                    if (event.key === "Enter" || event.key === " ") {
                      event.preventDefault();
                      openQuestionnaire(item.id).catch((err) => setError(err.message));
                    }
                  }}
                >
                  <div className="feed-card-head">
                    <div>
                      <h3>{item.title}</h3>
                      <p>{questionnaireStatusLabel(item.submission_status)}</p>
                    </div>
                    <button
                      className="secondary-button"
                      type="button"
                      onClick={(event) => {
                        event.stopPropagation();
                        openQuestionnaire(item.id).catch((err) => setError(err.message));
                      }}
                    >
                      Apri
                    </button>
                  </div>
                  <p>{item.description || "Nessuna descrizione disponibile."}</p>
                  <div className="history-meta-grid">
                    <span>Invii consentiti: {formatQuestionnaireLimit(item.max_user_submissions, "invio", "invii")}</span>
                    <span>Modifiche consentite: {formatQuestionnaireLimit(item.max_completed_submission_edits, "modifica", "modifiche")}</span>
                    <span>Invii completati: {Number(item.user_completed_submission_count || 0)}</span>
                    <span>Ultimo stato: {questionnaireStatusLabel(item.submission_status)}</span>
                  </div>
                </article>
              ))}
            </div>
          ) : <p className="muted-small">Nessun questionario disponibile.</p>}
          {error ? <p className="error-text">{error}</p> : null}
        </Panel>
      </>
    );
  }

  return (
    <>
      <Hero kicker="Questionari" title={`Questionario <span>${selectedQuestionnaireTitle || "selezionato"}</span>`} subtitle="Compila il questionario selezionato e salva in bozza oppure completa l'invio." description="Gli allegati caricati durante la compilazione vengono salvati in un repository questionari separato e resi visibili all'Hub nella Libreria." cardTitle="Compilazione" cardCopy="Seleziona un questionario dalla colonna destra, compila le sezioni richieste e salva o completa l'invio." items={["Domande", "Bozza", "Invio finale"]} />
      <Panel title={`Questionario ${selectedQuestionnaireTitle ? `"${selectedQuestionnaireTitle}"` : ""}`.trim()} copy="Compila il questionario selezionato e salva in bozza oppure completa l'invio.">
          <div className="doc-actions horizontal">
            <button className="secondary-button" type="button" onClick={() => setViewMode("overview")}>
              ← Torna all'anteprima
            </button>
          </div>
          {questionnaire ? (
            <>
              <div className="feed-card">
                <p className="muted-small">
                  {maxCompletedEdits < 0
                    ? "Modifiche dopo il completamento: illimitate."
                    : `Modifiche dopo il completamento: ${maxCompletedEdits}.`}
                  {" | "}
                  {maxUserSubmissions < 0
                    ? "Invii consentiti: illimitati."
                    : `Invii consentiti: ${maxUserSubmissions}.`}
                </p>
                {canStartNewResponse ? (
                  <div className="doc-actions horizontal">
                    <button
                      className="secondary-button"
                      type="button"
                      onClick={() => {
                        setAnswers({});
                        setFilesByQuestion({});
                        setNewResponseMode(true);
                      }}
                    >
                      Nuova risposta
                    </button>
                  </div>
                ) : null}
              </div>
              <QuestionnairePreview questionnaire={questionnaire} hideHeader disabled={isReadOnlyCompleted} answers={answers} onAnswerChange={(key, value) => setAnswers((current) => ({ ...current, [key]: value }))} fileInputs={(key, nextFiles) => setFilesByQuestion((current) => ({ ...current, [key]: nextFiles }))} />
              <div className="doc-actions horizontal">
                <button className="secondary-button" type="button" disabled={isReadOnlyCompleted} onClick={() => submitQuestionnaire("draft")}>Salva bozza</button>
                <button className="primary-button" type="button" disabled={isReadOnlyCompleted} onClick={() => submitQuestionnaire("completed")}>
                  {isEditingCompletedResponse ? "Modifica risposta" : "Completa questionario"}
                </button>
              </div>
              {submission ? <p className="muted-small">Stato attuale: {submission.status} | ultimo aggiornamento {formatDateTime(submission.updated_at)}</p> : null}
              {isReadOnlyCompleted ? <p className="muted-small">Hai gia completato questo questionario e l'Hub non consente modifiche successive.</p> : null}
            </>
          ) : <p className="muted-small">Nessun questionario disponibile.</p>}
          {error ? <p className="error-text">{error}</p> : null}
          {(questionnaire?.support_documents || []).length ? (
            <div className="list-stack">
              {questionnaire.support_documents.map((document) => (
                <article key={document.id} className="feed-card">
                  <div className="feed-card-head">
                    <div>
                      <h3>{document.file_name}</h3>
                      <p>{document.size_kb} KB</p>
                    </div>
                    <a className="secondary-button" href={`/api/questionnaires/${questionnaire.id}/support-documents/${document.id}/download`}>Download</a>
                  </div>
                  <p>Documento di supporto collegato al questionario selezionato.</p>
                </article>
              ))}
            </div>
          ) : null}
        </Panel>
    </>
  );
}

function PortalBoardPage({ session }) {
  const [posts, setPosts] = useState([]);
  const [documents, setDocuments] = useState([]);
  const [commentDrafts, setCommentDrafts] = useState({});
  const [editingCommentId, setEditingCommentId] = useState(null);
  const [editingCommentBody, setEditingCommentBody] = useState("");
  const [form, setForm] = useState({ title: "", body: "", visibility: "public", document_id: "", rights_confirmed: false });
  const [error, setError] = useState("");

  async function loadBoard() {
    const [boardData, docsData] = await Promise.all([
      api(`/api/portal/board?requester_user_id=${session.id}&requester_role=user`),
      api(`/api/portal/documents?requester_user_id=${session.id}&requester_role=user&owner_only=true`),
    ]);
    setPosts(boardData.items || []);
    setDocuments(docsData.items || []);
  }

  useEffect(() => {
    loadBoard().catch((err) => setError(err.message));
  }, [session.id]);

  const publicShareableDocuments = useMemo(
    () => documents.filter((item) => item.visibility === "public" && item.access_right === "open_access" && item.public_share_confirmed),
    [documents],
  );

  useEffect(() => {
    if (form.visibility !== "public" || !form.document_id) {
      return;
    }
    const allowedIds = new Set(publicShareableDocuments.map((item) => String(item.id)));
    if (!allowedIds.has(String(form.document_id))) {
      setForm((current) => ({ ...current, document_id: "" }));
    }
  }, [form.document_id, form.visibility, publicShareableDocuments]);

  async function publish(event) {
    event.preventDefault();
    if (form.visibility === "public" && !form.rights_confirmed) {
      setError("Conferma i diritti di condivisione prima di pubblicare in bacheca.");
      return;
    }
    setError("");
    await api("/api/portal/board/posts", {
      method: "POST",
      json: {
        author_user_id: session.id,
        title: form.title,
        body: form.body,
        visibility: form.visibility,
        rights_confirmed: form.rights_confirmed,
        document_id: form.document_id ? Number(form.document_id) : null,
      },
    });
    setForm({ title: "", body: "", visibility: "public", document_id: "", rights_confirmed: false });
    await loadBoard();
  }

  async function comment(postId) {
    const body = String(commentDrafts[postId] || "").trim();
    if (!body) return;
    await api("/api/portal/board/comments", { method: "POST", json: { post_id: postId, author_user_id: session.id, body } });
    setCommentDrafts((current) => ({ ...current, [postId]: "" }));
    await loadBoard();
  }

  async function saveCommentEdit() {
    const body = String(editingCommentBody || "").trim();
    if (!editingCommentId || !body) {
      return;
    }
    await api("/api/portal/board/comments", {
      method: "PUT",
      json: {
        comment_id: editingCommentId,
        requester_user_id: session.id,
        requester_role: "user",
        body,
      },
    });
    setEditingCommentId(null);
    setEditingCommentBody("");
    await loadBoard();
  }

  async function removeComment(commentId) {
    await api(`/api/portal/board/comments?comment_id=${commentId}&requester_user_id=${session.id}&requester_role=user`, {
      method: "DELETE",
    });
    if (editingCommentId === commentId) {
      setEditingCommentId(null);
      setEditingCommentBody("");
    }
    await loadBoard();
  }

  async function removePost(postId) {
    await api(`/api/portal/board/posts?post_id=${postId}&requester_user_id=${session.id}&requester_role=user`, {
      method: "DELETE",
    });
    await loadBoard();
  }

  return (
    <>
      <Hero kicker="Bacheca" title={"Condivisione <span>pubblica</span>"} subtitle="Feed istituzionale per pubblicazioni, iniziative e aggiornamenti condivisi fra utenti del portale." description="I post pubblici sono visibili a tutta la piattaforma; quelli riservati all'Hub restano fuori dalla bacheca pubblica ma restano tracciati nel database del portale." cardTitle="Uso consigliato" cardCopy="Usa la bacheca per condividere risultati sintetici, annunci progettuali e documenti che vuoi rendere visibili al network." items={["Post pubblici", "Documento allegato", "Commenti rapidi"]} />
      <Panel title="Nuovo post" copy="Pubblica un contributo in bacheca e collega, se vuoi, un documento gia configurato per la condivisione pubblica.">
        <form className="stack-form" onSubmit={publish}>
          <input placeholder="Titolo post" value={form.title} onChange={(event) => setForm((current) => ({ ...current, title: event.target.value }))} />
          <textarea rows={3} placeholder="Testo del contributo" value={form.body} onChange={(event) => setForm((current) => ({ ...current, body: event.target.value }))} />
          <div className="split-grid">
            <select value={form.visibility} onChange={(event) => setForm((current) => ({ ...current, visibility: event.target.value }))}>
              <option value="public">Pubblico</option>
              <option value="hub">Solo Hub</option>
            </select>
            <select value={form.document_id} onChange={(event) => setForm((current) => ({ ...current, document_id: event.target.value }))}>
              <option value="">Nessun documento allegato</option>
              {(form.visibility === "public" ? publicShareableDocuments : documents).map((item) => <option key={item.id} value={item.id}>{item.title}</option>)}
            </select>
          </div>
          <label className="checkbox-row">
            <input
              type="checkbox"
              checked={form.rights_confirmed}
              onChange={(event) => setForm((current) => ({ ...current, rights_confirmed: event.target.checked }))}
            />
            <span>Confermo che il testo del post e gli eventuali allegati possono essere condivisi secondo i diritti di open access dichiarati.</span>
          </label>
          {form.visibility === "public" ? <p className="muted-small">Nel menu allegati compaiono solo i documenti gia pubblici e marcati come Open Access.</p> : null}
          <button className="primary-button" type="submit">Pubblica</button>
          {error ? <p className="error-text">{error}</p> : null}
        </form>
      </Panel>
      <Panel title="Feed" copy="Contributi visibili all'utente corrente nella bacheca del portale.">
        <div className="list-stack">
          {posts.map((post) => (
            <article key={post.id} className="feed-card">
              <div className="feed-card-head">
                <div>
                  <h3>{post.title}</h3>
                  <p>{post.author_name} | {formatDateTime(post.created_at)} | {post.visibility}</p>
                </div>
                <div className="doc-actions horizontal">
                  {post.document_title ? <span className="token">{post.document_title}</span> : null}
                  {post.author_user_id === session.id ? (
                    <button className="secondary-button" type="button" onClick={() => removePost(post.id).catch((err) => setError(err.message))}>
                      Elimina post
                    </button>
                  ) : null}
                </div>
              </div>
              <p>{post.body}</p>
              {post.visibility === "public" && post.rights_confirmed ? <p className="muted-small">Condivisione pubblica confermata dall'autore.</p> : null}
              <div className="comment-stack">
                {(post.comments || []).map((comment) => (
                  <div key={comment.id} className="comment-item">
                    <strong>{comment.author_name}</strong>
                    {editingCommentId === comment.id ? (
                      <>
                        <textarea rows={3} value={editingCommentBody} onChange={(event) => setEditingCommentBody(event.target.value)} />
                        <div className="doc-actions horizontal">
                          <button className="secondary-button" type="button" onClick={() => { setEditingCommentId(null); setEditingCommentBody(""); }}>
                            Annulla
                          </button>
                          <button className="secondary-button" type="button" onClick={() => saveCommentEdit().catch((err) => setError(err.message))}>
                            Salva modifica
                          </button>
                        </div>
                      </>
                    ) : (
                      <>
                        <span>{comment.body}</span>
                        {comment.author_user_id === session.id ? (
                          <div className="doc-actions horizontal">
                            <button className="secondary-button" type="button" onClick={() => { setEditingCommentId(comment.id); setEditingCommentBody(comment.body || ""); }}>
                              Modifica
                            </button>
                            <button className="secondary-button" type="button" onClick={() => removeComment(comment.id).catch((err) => setError(err.message))}>
                              Elimina
                            </button>
                          </div>
                        ) : null}
                      </>
                    )}
                  </div>
                ))}
              </div>
              <div className="doc-actions horizontal">
                <input className="comment-input" placeholder="Commenta il post" value={commentDrafts[post.id] || ""} onChange={(event) => setCommentDrafts((current) => ({ ...current, [post.id]: event.target.value }))} />
                <button className="secondary-button" type="button" onClick={() => comment(post.id)}>Invia</button>
              </div>
            </article>
          ))}
        </div>
      </Panel>
    </>
  );
}

function PortalDialoguePage({ session, hubUser }) {
  const [documents, setDocuments] = useState([]);
  const [dialogue, setDialogue] = useState({ conversation: null, messages: [] });
  const [draft, setDraft] = useState("");
  const [attachmentDocumentId, setAttachmentDocumentId] = useState("");
  const [uploadedFiles, setUploadedFiles] = useState([]);
  const [error, setError] = useState("");

  async function loadDialogue() {
    const [dialogueData, docsData] = await Promise.all([
      api(`/api/portal/dialogue?user_id=${session.id}&requester_role=user&requester_user_id=${session.id}`),
      api(`/api/portal/documents?requester_user_id=${session.id}&requester_role=user&owner_only=true`),
    ]);
    setDialogue(dialogueData);
    setDocuments(docsData.items || []);
  }

  useEffect(() => {
    loadDialogue().catch((err) => setError(err.message));
  }, [session.id]);

  async function sendMessage(event) {
    event.preventDefault();
    if (!draft.trim()) return;
    const body = new FormData();
    body.append("user_id", String(session.id));
    body.append("sender_user_id", String(session.id));
    body.append("sender_role", "user");
    body.append("body", draft);
    if (attachmentDocumentId) {
      body.append("attachment_document_id", String(attachmentDocumentId));
    }
    Array.from(uploadedFiles || []).forEach((file) => body.append("files", file));
    await api("/api/portal/dialogue/messages/upload", { method: "POST", body });
    setDraft("");
    setAttachmentDocumentId("");
    setUploadedFiles([]);
    await loadDialogue();
  }

  const dialogueMessages = (dialogue.messages || []).map((item) => ({
    id: item.id,
    role: item.sender_role === "hub" ? "hub" : "user",
    title: item.sender_role === "hub" ? (hubUser?.name || "Rome Technopole Hub") : (session.name || "Utente"),
    body: item.body,
    meta: item.attachment_document_title || item.attachment_title || "",
    attachments: item.attachments || [],
  }));

  const latestMessage = dialogueMessages[dialogueMessages.length - 1];
  const selectedAttachmentTitle = attachmentDocumentId
    ? documents.find((item) => String(item.id) === String(attachmentDocumentId))?.title || ""
    : "";

  return (
    <>
      <Hero kicker="Dialogo" title={"Utente <span>e Hub</span>"} subtitle="Canale diretto con il Rome Technopole Hub per iniziative, richieste e follow-up collegati ai documenti caricati." description="Questo thread resta separato dalla bacheca pubblica e diventa il punto operativo per richieste mirate, con allegati documentali gia presenti nel repository." cardTitle="Controparti" cardCopy={`Conversazione attuale con ${hubUser?.name || "Rome Technopole Hub"}.`} items={["Messaggi diretti", "Documenti allegati", "Storico della conversazione"]} />
      <Panel title="Conversazione con l'Hub" copy="Il thread e persistito nel database locale del portale.">
        <div className="messenger-shell portal-dialogue-shell">
          <aside className="messenger-sidebar portal-dialogue-sidebar">
            <div className="messenger-thread-list">
              <article className="messenger-thread active portal-dialogue-thread">
                <strong>{hubUser?.name || "Rome Technopole Hub"}</strong>
                <span>{latestMessage?.body || "Nessun messaggio nella conversazione."}</span>
                {latestMessage?.meta ? <span className="history-meta">{latestMessage.meta}</span> : null}
              </article>
            </div>
          </aside>

          <div className="messenger-main">
            <div className="messenger-head">
              <h3>{hubUser?.name || "Rome Technopole Hub"}</h3>
              <p>Thread diretto tra utente e Hub con allegati documentali dal repository personale.</p>
            </div>

            <div className="messenger-messages">
              {dialogueMessages.length ? (
                dialogueMessages.map((item) => (
                  <article key={item.id} className={`messenger-bubble ${item.role}`}>
                    <strong>{item.title}</strong>
                    <p>{item.body}</p>
                    {item.meta ? <span className="history-meta">{item.meta}</span> : null}
                    {(item.attachments || []).length ? (
                      <div className="doc-actions horizontal">
                        {item.attachments.map((attachment) => (
                          <a
                            key={attachment.id}
                            className="secondary-button"
                            href={`/api/portal/dialogue/attachments/${attachment.id}/download?requester_role=user&requester_user_id=${session.id}`}
                          >
                            {attachment.file_name}
                          </a>
                        ))}
                      </div>
                    ) : null}
                  </article>
                ))
              ) : (
                <p className="muted-small">Nessun messaggio nella conversazione.</p>
              )}
            </div>

            <form className="messenger-compose" onSubmit={sendMessage}>
              <select value={attachmentDocumentId} onChange={(event) => setAttachmentDocumentId(event.target.value)}>
                <option value="">Nessun documento allegato</option>
                {documents.map((item) => <option key={item.id} value={item.id}>{item.title}</option>)}
              </select>
              {selectedAttachmentTitle ? <p className="muted-small">Documento selezionato: {selectedAttachmentTitle}</p> : null}
              <input type="file" multiple onChange={(event) => setUploadedFiles(Array.from(event.target.files || []))} />
              {uploadedFiles.length ? <p className="muted-small">{uploadedFiles.length} file pronti per l'invio.</p> : null}
              <textarea rows={3} value={draft} onChange={(event) => setDraft(event.target.value)} placeholder="Scrivi un messaggio diretto all'Hub..." />
              <button className="primary-button" type="submit">Invia all'Hub</button>
            </form>
          </div>
        </div>
        {error ? <p className="error-text">{error}</p> : null}
      </Panel>
    </>
  );
}

function HubPortalPage({ hubUser, users }) {
  const [subPage, setSubPage] = useState("board");
  const [posts, setPosts] = useState([]);
  const [conversations, setConversations] = useState([]);
  const [selectedUserId, setSelectedUserId] = useState("");
  const [dialogue, setDialogue] = useState({ conversation: null, messages: [] });
  const [boardForm, setBoardForm] = useState({ body: "", title: "", visibility: "public", attachment_title: "", attachment_url: "" });
  const [messageDraft, setMessageDraft] = useState("");
  const [messageLibraryPath, setMessageLibraryPath] = useState("");
  const [messageUploadedFiles, setMessageUploadedFiles] = useState([]);
  const [libraryItems, setLibraryItems] = useState([]);
  const [error, setError] = useState("");

  async function loadHubData() {
    const [postsData, conversationsData, libraryData] = await Promise.all([
      api("/api/portal/board?requester_role=hub"),
      api("/api/portal/hub/conversations"),
      api("/api/library/files"),
    ]);
    setPosts(postsData.items || []);
    setConversations(conversationsData.items || []);
    setLibraryItems((libraryData.items || []).filter((item) => !isPortalDocument(item) && !isQuestionnaireDocument(item)));
  }

  useEffect(() => {
    loadHubData().catch((err) => setError(err.message));
  }, []);

  useEffect(() => {
    if (selectedUserId) {
      return;
    }
    const firstConversationUserId = conversations[0]?.user_id;
    const firstUserId = users[0]?.id;
    const nextUserId = firstConversationUserId || firstUserId || "";
    if (nextUserId) {
      setSelectedUserId(String(nextUserId));
    }
  }, [conversations, selectedUserId, users]);

  useEffect(() => {
    if (!selectedUserId) return;
    api(`/api/portal/dialogue?user_id=${selectedUserId}&requester_role=hub`)
      .then((data) => setDialogue(data))
      .catch((err) => setError(err.message));
  }, [selectedUserId]);

  async function publishBoardPost(event) {
    event.preventDefault();
    if (!boardForm.body.trim()) return;
    await api("/api/portal/board/posts", {
      method: "POST",
      json: {
        author_user_id: hubUser?.id,
        title: boardForm.title || "Contributo Hub",
        body: boardForm.body,
        visibility: boardForm.visibility,
        target_user_id: boardForm.visibility === "hub" && selectedUserId ? Number(selectedUserId) : null,
      },
    });
    setBoardForm({ body: "", title: "", visibility: "public", attachment_title: "", attachment_url: "" });
    await loadHubData();
  }

  async function sendDirectMessage(event) {
    event.preventDefault();
    if (!selectedUserId || !messageDraft.trim()) return;
    const body = new FormData();
    body.append("user_id", String(selectedUserId));
    body.append("sender_user_id", String(hubUser?.id || ""));
    body.append("sender_role", "hub");
    body.append("body", messageDraft);
    if (messageLibraryPath) {
      body.append("library_relative_path", messageLibraryPath);
    }
    Array.from(messageUploadedFiles || []).forEach((file) => body.append("files", file));
    await api("/api/portal/dialogue/messages/upload", { method: "POST", body });
    setMessageDraft("");
    setMessageLibraryPath("");
    setMessageUploadedFiles([]);
    await loadHubData();
    const data = await api(`/api/portal/dialogue?user_id=${selectedUserId}&requester_role=hub`);
    setDialogue(data);
  }

  async function removeHubPost(postId) {
    await api(`/api/portal/board/posts?post_id=${postId}&requester_user_id=${hubUser?.id || 0}&requester_role=hub`, {
      method: "DELETE",
    });
    await loadHubData();
  }

  async function removeHubComment(commentId) {
    await api(`/api/portal/board/comments?comment_id=${commentId}&requester_user_id=${hubUser?.id || 0}&requester_role=hub`, {
      method: "DELETE",
    });
    await loadHubData();
  }

  const selectedConversationMeta =
    conversations.find((item) => String(item.user_id) === String(selectedUserId)) ||
    users.find((item) => String(item.id) === String(selectedUserId));

  return (
    <>
      <Hero kicker="Hub e portale" title={"Hub <span>collaborazione</span>"} subtitle="Punto di raccordo fra workspace Hub e nuova applicazione utenti." description="Da qui l'Hub vede i documenti caricati dagli utenti, li filtra nel proprio ecosistema e puo ricondividere esiti, note e messaggi verso bacheca o dialoghi dedicati." cardTitle="Collegamento dati" cardCopy="I documenti del portale utenti entrano nel perimetro sorgenti del Report Agent come `Repository utenti`; il flusso inverso resta controllato dall'Hub." items={["Repository utenti visibile", "Bacheca centralizzata", "Messaggi diretti Hub-utenti"]} />

      <div className="subnav-strip" role="tablist" aria-label="Sezioni Hub e utenti">
        <button type="button" className={subPage === "board" ? "subnav-item active" : "subnav-item"} onClick={() => setSubPage("board")}>
          Bacheca
        </button>
        <button type="button" className={subPage === "dialogue" ? "subnav-item active" : "subnav-item"} onClick={() => setSubPage("dialogue")}>
          Dialogo
        </button>
      </div>

      {subPage === "board" ? (
        <>
      <Panel title="Pubblica in bacheca" copy="Contributi editoriali e aggiornamenti condivisi dal lato Hub verso la bacheca del portale.">
        <form className="stack-form" onSubmit={publishBoardPost}>
          <div className="split-grid">
            <input placeholder="Titolo condivisione" value={boardForm.title} onChange={(event) => setBoardForm((current) => ({ ...current, title: event.target.value }))} />
            <select value={boardForm.visibility} onChange={(event) => setBoardForm((current) => ({ ...current, visibility: event.target.value }))}>
              <option value="public">Bacheca pubblica</option>
              <option value="hub">Post riservato all'Hub</option>
            </select>
          </div>
          <select value={selectedUserId} onChange={(event) => setSelectedUserId(event.target.value)}>
            <option value="">Nessun utente selezionato</option>
            {users.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
          </select>
          <textarea rows={3} placeholder="Nota, esito analitico o messaggio da condividere in bacheca" value={boardForm.body} onChange={(event) => setBoardForm((current) => ({ ...current, body: event.target.value }))} />
          <div className="split-grid">
            <input placeholder="Titolo allegato / artefatto" value={boardForm.attachment_title} onChange={(event) => setBoardForm((current) => ({ ...current, attachment_title: event.target.value }))} />
            <input placeholder="URL artefatto opzionale" value={boardForm.attachment_url} onChange={(event) => setBoardForm((current) => ({ ...current, attachment_url: event.target.value }))} />
          </div>
          <button className="primary-button" type="submit">Pubblica in bacheca</button>
          {error ? <p className="error-text">{error}</p> : null}
        </form>
      </Panel>

      <Panel title="Bacheca" copy="Feed condiviso del portale utenti, separato dalle conversazioni dirette.">
          <div className="list-stack compact-list">
            {posts.map((post) => (
              <article key={post.id} className="feed-card compact">
                <div className="feed-card-head">
                  <div>
                    <h3>{post.title}</h3>
                    <p>{post.author_name} | {post.visibility} | {formatDateTime(post.created_at)}</p>
                  </div>
                  {post.author_user_id === hubUser?.id ? (
                    <button className="secondary-button" type="button" onClick={() => removeHubPost(post.id).catch((err) => setError(err.message))}>
                      Elimina post
                    </button>
                  ) : null}
                </div>
                <span>{post.body}</span>
                {(post.comments || []).length ? (
                  <div className="comment-stack">
                    {post.comments.map((comment) => (
                      <div key={comment.id} className="comment-item">
                        <strong>{comment.author_name}</strong>
                        <span>{comment.body}</span>
                        {comment.author_user_id === hubUser?.id ? (
                          <div className="doc-actions horizontal">
                            <button className="secondary-button" type="button" onClick={() => removeHubComment(comment.id).catch((err) => setError(err.message))}>
                              Elimina risposta
                            </button>
                          </div>
                        ) : null}
                      </div>
                    ))}
                  </div>
                ) : null}
              </article>
            ))}
          </div>
        </Panel>
        </>
      ) : null}

      {subPage === "dialogue" ? (
      <Panel title="Conversazioni Hub" copy="Messaggistica diretta stile messenger tra Hub e utenti del portale.">
        <div className="messenger-shell">
          <aside className="messenger-sidebar">
            <div className="messenger-thread-list">
              {(conversations.length ? conversations : users).map((item) => {
                const userId = item.user_id || item.id;
                const label = item.user_name || item.name;
                const meta = item.updated_at ? `Aggiornato ${formatDateTime(item.updated_at)}` : "Nessun messaggio";
                return (
                  <button
                    key={`thread-${userId}`}
                    type="button"
                    className={String(selectedUserId) === String(userId) ? "messenger-thread active" : "messenger-thread"}
                    onClick={() => setSelectedUserId(String(userId))}
                  >
                    <strong>{label}</strong>
                    <span>{meta}</span>
                  </button>
                );
              })}
            </div>
          </aside>

          <div className="messenger-main">
            <div className="messenger-head">
              <h3>{selectedConversationMeta?.user_name || selectedConversationMeta?.name || "Seleziona una conversazione"}</h3>
              <p>{selectedConversationMeta?.user_organization || selectedConversationMeta?.organization || "Thread diretto Hub-utente"}</p>
            </div>

            <div className="messenger-messages">
              {(dialogue.messages || []).length ? (
                dialogue.messages.map((item) => (
                  <article key={item.id} className={item.sender_role === "hub" ? "messenger-bubble hub" : "messenger-bubble user"}>
                    <strong>{item.sender_role === "hub" ? "Hub" : item.sender_name}</strong>
                    <p>{item.body}</p>
                    {item.attachment_title || item.attachment_document_title ? (
                      <span className="history-meta">{item.attachment_title || item.attachment_document_title}</span>
                    ) : null}
                    {(item.attachments || []).length ? (
                      <div className="doc-actions horizontal">
                        {item.attachments.map((attachment) => (
                          <a
                            key={attachment.id}
                            className="secondary-button"
                            href={`/api/portal/dialogue/attachments/${attachment.id}/download?requester_role=hub`}
                          >
                            {attachment.file_name}
                          </a>
                        ))}
                      </div>
                    ) : null}
                  </article>
                ))
              ) : (
                <p className="muted-small">Nessun messaggio nella conversazione selezionata.</p>
              )}
            </div>

            <form className="messenger-compose" onSubmit={sendDirectMessage}>
              <select value={messageLibraryPath} onChange={(event) => setMessageLibraryPath(event.target.value)}>
                <option value="">Nessun file dalla libreria Hub</option>
                {libraryItems.map((item) => (
                  <option key={item.relative_path} value={item.relative_path}>
                    {item.name}
                  </option>
                ))}
              </select>
              <input type="file" multiple onChange={(event) => setMessageUploadedFiles(Array.from(event.target.files || []))} />
              {messageUploadedFiles.length ? <p className="muted-small">{messageUploadedFiles.length} file pronti per l'invio.</p> : null}
              <textarea rows={3} value={messageDraft} onChange={(event) => setMessageDraft(event.target.value)} placeholder="Scrivi un messaggio diretto all'utente..." />
              <button className="primary-button" type="submit" disabled={!selectedUserId}>Invia messaggio diretto</button>
            </form>
          </div>
        </div>
      </Panel>
      ) : null}
    </>
  );
}

function formatDateTime(value) {
  try {
    return new Date(value).toLocaleString("it-IT", { dateStyle: "short", timeStyle: "short" });
  } catch {
    return value || "";
  }
}

function buildXCandidates(datasetMeta) {
  const dateColumns = datasetMeta?.date_columns || [];
  const categoryColumns = datasetMeta?.categorical_columns || [];
  const allColumns = datasetMeta?.columns || [];
  return dateColumns
    .concat(categoryColumns.filter((item) => !dateColumns.includes(item)))
    .concat(allColumns.filter((item) => !dateColumns.includes(item) && !categoryColumns.includes(item)));
}

function normalizeBuilderConfig(config) {
  return {
    ...config,
    top_n: Number(config.top_n || 12),
    width: Number(config.width || 12),
    height: Number(config.height || 7),
    label_font_size: Number(config.label_font_size || 10),
  };
}

export default App;
