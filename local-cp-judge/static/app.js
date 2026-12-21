/**
 * Local CP Judge — Frontend Application State & Controller
 * Strict Anti-"Vibe-Coded" Design: Zero Emojis, Lucide Icons, Shadcn Zinc Dark Tokens
 */

"use strict";

function isInvalidClientSessionId(sid) {
  return !sid || !/^[a-zA-Z0-9_\-]{8,64}$/.test(sid) || /^(usr_|default$|admin$|root$|system$|null$|undefined$)/i.test(sid);
}

function getOrCreateSessionId() {
  const KEY = "localcp_session_id";
  let sid = null;
  try {
    sid = localStorage.getItem(KEY);
  } catch (e) {
    console.debug("localStorage unavailable when reading session id:", e);
  }

  if (isInvalidClientSessionId(sid)) {
    // Try to get existing session from document.cookie as backup
    const m = document.cookie && document.cookie.match(/(?:^|;\s*)cp_session_id=([a-zA-Z0-9_\-]{8,64})/);
    if (m && m[1] && !isInvalidClientSessionId(m[1])) {
      sid = m[1];
    } else {
      const rand = (window.crypto && window.crypto.randomUUID)
        ? window.crypto.randomUUID().replace(/-/g, "")
        : (Math.random().toString(36).slice(2) + Date.now().toString(36));
      sid = `u_${rand}`.slice(0, 32);
    }
    try {
      localStorage.setItem(KEY, sid);
    } catch (e) {
      console.debug("localStorage unavailable when persisting session id:", e);
    }
  }

  // Ensure cookie is always synchronized for persistence across reloads/resets
  try {
    document.cookie = `cp_session_id=${sid}; path=/; max-age=31536000; SameSite=Lax`;
  } catch (e) {
    console.debug("Cookie sync failed:", e);
  }

  return sid;
}

let SESSION_ID = getOrCreateSessionId();

function setVerifiedGuestSessionId(newSid) {
  if (isInvalidClientSessionId(newSid)) return;
  SESSION_ID = newSid;
  try {
    localStorage.setItem("localcp_session_id", newSid);
    document.cookie = `cp_session_id=${newSid}; path=/; max-age=31536000; SameSite=Lax`;
  } catch (e) {
    console.debug("Failed to persist verified guest session:", e);
  }
}

function getActiveScopeKey() {
  return (typeof state !== "undefined" && state.authUser && state.authUser.user_id)
    ? state.authUser.user_id
    : SESSION_ID;
}

function getCookieValue(name) {
  try {
    const escaped = name.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    const m = document.cookie && document.cookie.match(new RegExp(`(?:^|;\\s*)${escaped}=([^;]+)`));
    return m && m[1] ? decodeURIComponent(m[1]) : "";
  } catch (e) {
    return "";
  }
}

// Attach X-Session-Id for anonymous guest requests and X-CSRF-Token on unsafe /api/ calls.
const _origFetch = window.fetch.bind(window);
window.fetch = async function (input, init = {}) {
  const urlStr = typeof input === "string" ? input : (input && input.url ? input.url : "");
  if (urlStr.startsWith("/api/")) {
    const method = String((init && init.method) || (input instanceof Request ? input.method : "GET")).toUpperCase();
    const headers = new Headers(init.headers || (input instanceof Request ? input.headers : undefined));
    const isAuthenticated = typeof state !== "undefined" && Boolean(state.authUser && state.authUser.user_id);
    if (!isAuthenticated && !headers.has("X-Session-Id")) {
      headers.set("X-Session-Id", SESSION_ID);
    }
    if (["POST", "PUT", "DELETE", "PATCH"].includes(method) && !headers.has("X-CSRF-Token")) {
      let csrf = getCookieValue("cp_csrf_token");
      if (!csrf) {
        try {
          await _origFetch("/api/session");
          csrf = getCookieValue("cp_csrf_token");
        } catch (e) {
          console.debug("CSRF bootstrap skipped:", e);
        }
      }
      if (csrf) {
        headers.set("X-CSRF-Token", csrf);
      }
    }
    init = { ...init, headers };
  }
  return _origFetch(input, init);
};

// Shared JSON API helper with AbortController timeout and structured error detail.
window.apiFetch = async function apiFetch(url, options = {}) {
  const timeoutMs = Number(options.timeoutMs || 20000);
  const controller = options.signal ? null : new AbortController();
  const timerId = controller ? setTimeout(() => controller.abort(), timeoutMs) : null;
  const fetchOpts = { ...options };
  delete fetchOpts.timeoutMs;
  if (controller) fetchOpts.signal = controller.signal;
  try {
    const res = await fetch(url, fetchOpts);
    let data = null;
    const contentType = (res.headers.get("content-type") || "").toLowerCase();
    if (contentType.includes("application/json")) {
      data = await res.json().catch(() => null);
    }
    if (!res.ok) {
      const err = new Error((data && data.detail) || `HTTP ${res.status} on ${url}`);
      err.status = res.status;
      err.detail = (data && data.detail) || "";
      err.data = data;
      throw err;
    }
    return data;
  } finally {
    if (timerId !== null) clearTimeout(timerId);
  }
};

const state = {
  authUser: null,
  importToken: "",
  systemStatus: null,
  theme: "leetcode-dark",
  layout: {
    navSidebarOpen: true,
    sidebarDock: "left",
    sidebarWidth: 245,
    statementWidth: null,
    swapPanes: false,
  },
  allProblemStatuses: {},
  contests: [],
  activeContestId: null,
  contestMeta: null,
  activeProblemId: null,
  activeProblem: null,
  statementFormat: "auto", // "auto" (Dark Markdown/HTML) or "pdf"
  activeLang: "python", // Python is default
  activeRefPath: null,
  isReferenceMode: false,
  isDirty: false,
  lastModified: 0,
  autoSync: true,
  monacoEditor: null,
  monacoDiffEditor: null,
  diffViewMode: "text", // "text" or "diff"
  activeTestcase: null,
  customTests: [],
  problemStatuses: {},
  editorFontSize: parseFloat(localStorage.getItem("obsidian_editor_font_size_v2")) || 16,
  isWordWrap: localStorage.getItem("local_cp_word_wrap") === "true",
  isMonacoReady: false,
  testResults: [],
  sampleTests: [],
  activeSampleName: null,
  sampleDirty: false,
  activeFilter: "all",
  activeEventSource: null,
  activeJudgeController: null,
  isJudging: false,
  judgeTotalTests: 0,
  isConsoleOpen: true,
  consoleHeight: 240,
  isSidebarOpen: true,
  leftTab: "description",
  solutionsCache: {},
  solutionViewLang: "python",
  solutionSelectedVariant: { python: 0, java: 0, cpp: 0 },
  checklistFilter: "all",
  checklistSearch: "",
  analyticsSort: "weakest",
  analyticsCache: null,
  compareModeByProblem: {},
  reviews: {},
  activeCheckerConfig: null,
  submissionHistoryMap: {},
  acceptedCodeMap: {},
  acceptedMetaMap: {},
  activeSubmissionId: null,
  activeSubmissionEntry: null,
  lastJudgeSuite: null,
  lastCompileError: "",
  checklist: {
    contests: {},
    updated_at: 0,
  },
  timer: {
    mode: "practice", // "practice" or "contest"
    countdownTargetSec: 7200,
    isRunning: false,
    intervalId: null,
    contests: {},
  },
};

// =====================================================================
// DOM Elements Cache
// =====================================================================
const elements = {
  contestSelect: document.getElementById("contest-select"),
  btnContestChecklist: document.getElementById("btn-contest-checklist"),
  contestChecklistIcon: document.getElementById("contest-checklist-icon"),
  contestChecklistBadge: document.getElementById("contest-checklist-badge"),
  btnMockQuiz: document.getElementById("btn-mock-quiz"),
  problemSelect: document.getElementById("problem-select"),
  activeProblemDot: document.getElementById("active-problem-dot"),
  btnPrevProblem: document.getElementById("btn-prev-problem"),
  btnNextProblem: document.getElementById("btn-next-problem"),
  btnTopRun: document.getElementById("btn-top-run"),
  btnTopSubmit: document.getElementById("btn-top-submit"),
  btnTopStop: document.getElementById("btn-top-stop"),
  mobilePaneSwitcher: document.getElementById("mobile-pane-switcher"),
  btnUpload: document.getElementById("btn-upload"),
  uploadInput: document.getElementById("upload-input"),
  btnPracticeFolders: document.getElementById("btn-practice-folders"),
  btnToolchainStatus: document.getElementById("btn-toolchain-status"),
  toolchainSummaryText: document.getElementById("toolchain-summary-text"),

  // Sidebar Controls & Drag-Drop Layout
  btnToggleNavSidebar: document.getElementById("btn-toggle-nav-sidebar"),
  btnCloseNavSidebar: document.getElementById("btn-close-nav-sidebar"),
  btnSidebarSwapDock: document.getElementById("btn-sidebar-swap-dock"),
  btnSwapPanes: document.getElementById("btn-swap-panes"),
  workspaceLayout: document.getElementById("workspace-layout"),
  paneSidebar: document.getElementById("pane-sidebar"),
  resizerSidebar: document.getElementById("resizer-sidebar"),
  sidebarDragHandle: document.getElementById("sidebar-drag-handle"),
  sidebarFilterInput: document.getElementById("sidebar-filter-input"),
  sidebarProblemList: document.getElementById("sidebar-problem-list"),
  sidebarDropzone: document.getElementById("sidebar-dropzone"),
  dockDropLeft: document.getElementById("dock-drop-left"),
  dockDropRight: document.getElementById("dock-drop-right"),
  statementDragHeader: document.getElementById("statement-drag-header"),
  editorDragHeader: document.getElementById("editor-drag-header"),
  btnToggleSidebar: document.getElementById("btn-toggle-sidebar"),
  btnCollapseSidebar: document.getElementById("btn-collapse-sidebar"),

  // Landing Page, Authentication & Theme Picker
  landingView: document.getElementById("landing-view"),
  btnBrandLanding: document.getElementById("btn-brand-landing"),
  landingStatContests: document.getElementById("landing-stat-contests"),
  landingStatProblems: document.getElementById("landing-stat-problems"),
  btnAuthTabLogin: document.getElementById("btn-auth-tab-login"),
  btnAuthTabSignup: document.getElementById("btn-auth-tab-signup"),
  authForm: document.getElementById("auth-form"),
  authDisplayWrap: document.getElementById("auth-display-wrap"),
  authDisplayName: document.getElementById("auth-display-name"),
  authUsername: document.getElementById("auth-username"),
  authPassword: document.getElementById("auth-password"),
  authMigrateWrap: document.getElementById("auth-migrate-wrap"),
  chkMigrateGuest: document.getElementById("chk-migrate-guest"),
  authErrorBox: document.getElementById("auth-error-box"),
  btnAuthSubmit: document.getElementById("btn-auth-submit"),
  authSubmitLabel: document.getElementById("auth-submit-label"),
  btnContinueGuest: document.getElementById("btn-continue-guest"),
  btnThemePicker: document.getElementById("btn-theme-picker"),
  themeModal: document.getElementById("theme-modal"),
  btnCloseThemeModal: document.getElementById("btn-close-theme-modal"),
  btnCloseThemeDone: document.getElementById("btn-close-theme-done"),
  themeGalleryGrid: document.getElementById("theme-gallery-grid"),
  btnUserAccount: document.getElementById("btn-user-account"),
  userAvatarInitial: document.getElementById("user-avatar-initial"),
  userAccountLabel: document.getElementById("user-account-label"),
  accountModal: document.getElementById("account-modal"),
  btnCloseAccountModal: document.getElementById("btn-close-account-modal"),
  accountModalTitle: document.getElementById("account-modal-title"),
  accountProfileCard: document.getElementById("account-profile-card"),
  btnAccountSwitchLanding: document.getElementById("btn-account-switch-landing"),
  btnAccountLogout: document.getElementById("btn-account-logout"),

  // Contest Mode Switch & Contest / Question Timers
  btnModePractice: document.getElementById("btn-mode-practice"),
  btnModeContest: document.getElementById("btn-mode-contest"),
  contestTimer: document.getElementById("contest-timer"),
  contestTimerTag: document.getElementById("contest-timer-tag"),
  btnTimerBreakdown: document.getElementById("btn-timer-breakdown"),
  timerDisplay: document.getElementById("timer-display"),
  questionTimerSegment: document.getElementById("question-timer-segment"),
  questionTimerLabel: document.getElementById("question-timer-label"),
  questionTimerDisplay: document.getElementById("question-timer-display"),
  contestScorePill: document.getElementById("contest-score-pill"),
  btnTimerToggle: document.getElementById("btn-timer-toggle"),
  timerToggleIcon: document.getElementById("timer-toggle-icon"),
  btnTimerReset: document.getElementById("btn-timer-reset"),
  btnTimerMode: document.getElementById("btn-timer-mode"),
  timerModeBadge: document.getElementById("timer-mode-badge"),
  timerBreakdownModal: document.getElementById("timer-breakdown-modal"),
  btnCloseTimerModal: document.getElementById("btn-close-timer-modal"),
  timerModalTitle: document.getElementById("timer-modal-title"),
  vcEndedBanner: document.getElementById("vc-ended-banner"),
  vcEndedTitle: document.getElementById("vc-ended-title"),
  vcEndedSubtitle: document.getElementById("vc-ended-subtitle"),
  btnVcUpsolve: document.getElementById("btn-vc-upsolve"),
  vcSetupBar: document.getElementById("vc-setup-bar"),
  vcPresetBtns: Array.from(document.querySelectorAll("[data-vc-minutes]")),
  vcCustomMinutes: document.getElementById("vc-custom-minutes"),
  vcPenaltySelect: document.getElementById("vc-penalty-select"),
  modalContestTotal: document.getElementById("modal-contest-total"),
  modalContestClockLabel: document.getElementById("modal-contest-clock-label"),
  modalQuestionsSum: document.getElementById("modal-questions-sum"),
  modalSolvedProgress: document.getElementById("modal-solved-progress"),
  modalVcPenalty: document.getElementById("modal-vc-penalty"),
  vcScoreboardHint: document.getElementById("vc-scoreboard-hint"),
  vcScoreboardStrip: document.getElementById("vc-scoreboard-strip"),
  timerBreakdownList: document.getElementById("timer-breakdown-list"),
  btnVcStartPause: document.getElementById("btn-vc-start-pause"),
  vcStartPauseLabel: document.getElementById("vc-start-pause-label"),
  btnVcFinish: document.getElementById("btn-vc-finish"),
  btnResetContestTimer: document.getElementById("btn-reset-contest-timer"),

  // Contest Completion Checklist Modal
  contestChecklistModal: document.getElementById("contest-checklist-modal"),
  btnCloseChecklistModal: document.getElementById("btn-close-checklist-modal"),
  btnCloseChecklistDone: document.getElementById("btn-close-checklist-done"),
  checklistContestsSummary: document.getElementById("checklist-contests-summary"),
  checklistProblemsSummary: document.getElementById("checklist-problems-summary"),
  checklistOverallFill: document.getElementById("checklist-overall-fill"),
  checklistSearchInput: document.getElementById("checklist-search-input"),
  reviewDueCountBadge: document.getElementById("review-due-count-badge"),
  contestChecklistGrid: document.getElementById("contest-checklist-grid"),

  // Linked CP Practice Folders Modal
  practiceFoldersModal: document.getElementById("practice-folders-modal"),
  btnClosePracticeModal: document.getElementById("btn-close-practice-modal"),
  btnClosePracticeDone: document.getElementById("btn-close-practice-done"),
  practiceOnboardingCard: document.getElementById("practice-onboarding-card"),
  onboardingToolchainsSummary: document.getElementById("onboarding-toolchains-summary"),
  btnOnboardingCheckToolchains: document.getElementById("btn-onboarding-check-toolchains"),
  btnDismissOnboarding: document.getElementById("btn-dismiss-onboarding"),
  practiceFolderInput: document.getElementById("practice-folder-input"),
  btnLinkPracticeFolder: document.getElementById("btn-link-practice-folder"),
  cfHandleInput: document.getElementById("cf-handle-input"),
  btnSyncCfVerdicts: document.getElementById("btn-sync-cf-verdicts"),
  btnRescanPracticeFolders: document.getElementById("btn-rescan-practice-folders"),
  btnEnrichCfMetadata: document.getElementById("btn-enrich-cf-metadata"),
  btnFetchAllCses: document.getElementById("btn-fetch-all-cses"),
  practiceModalStatus: document.getElementById("practice-modal-status"),
  practiceFoldersList: document.getElementById("practice-folders-list"),

  // Import / Paste Problem Statement & Bookmarklet Modal
  importStatementModal: document.getElementById("import-statement-modal"),
  btnCloseImportModal: document.getElementById("btn-close-import-modal"),
  btnCloseImportCancel: document.getElementById("btn-close-import-cancel"),
  bookmarkletDragLink: document.getElementById("bookmarklet-drag-link"),
  btnCopyBookmarklet: document.getElementById("btn-copy-bookmarklet"),
  importStatementTextarea: document.getElementById("import-statement-textarea"),
  importModalStatus: document.getElementById("import-modal-status"),
  btnSaveImportedStatement: document.getElementById("btn-save-imported-statement"),
  btnOpenCurrentExt: document.getElementById("btn-open-current-ext"),

  // Left Column (Statement, Submissions & Official Solution)
  panePdf: document.getElementById("pane-pdf"),
  leftPaneTabs: document.getElementById("left-pane-tabs"),
  leftSubCount: document.getElementById("left-sub-count"),
  btnLeftTabSolution: document.getElementById("btn-left-tab-solution"),
  leftViewDescription: document.getElementById("left-view-description"),
  descriptionOriginHeader: document.getElementById("description-origin-header"),
  originContestLabel: document.getElementById("origin-contest-label"),
  btnReviewOriginContest: document.getElementById("btn-review-origin-contest"),
  leftViewSubmissions: document.getElementById("left-view-submissions"),
  leftViewSolution: document.getElementById("left-view-solution"),
  solutionEmptyState: document.getElementById("solution-empty-state"),
  solutionEmptyMsg: document.getElementById("solution-empty-msg"),
  solutionContentWrap: document.getElementById("solution-content-wrap"),
  btnSolLangPython: document.getElementById("btn-sol-lang-python"),
  btnSolLangJava: document.getElementById("btn-sol-lang-java"),
  btnSolLangCpp: document.getElementById("btn-sol-lang-cpp"),
  solVariantSelect: document.getElementById("sol-variant-select"),
  btnLoadOfficialSolution: document.getElementById("btn-load-official-solution"),
  btnCopyOfficialSolution: document.getElementById("btn-copy-official-solution"),
  solutionFileMeta: document.getElementById("solution-file-meta"),
  solutionCodePre: document.getElementById("solution-code-pre"),
  pdfViewer: document.getElementById("pdf-viewer"),
  pdfFallback: document.getElementById("pdf-fallback"),
  btnOpenImporter: document.getElementById("btn-open-importer"),
  btnTogglePdf: document.getElementById("btn-toggle-pdf"),
  btnOpenPdfExt: document.getElementById("btn-open-pdf-ext"),
  resizerCols: document.getElementById("resizer-cols"),

  // Left Submissions & Output History
  subAcceptedBar: document.getElementById("sub-accepted-bar"),
  subAcceptedPills: document.getElementById("sub-accepted-pills"),
  subEmptyState: document.getElementById("sub-empty-state"),
  subContentWrap: document.getElementById("sub-content-wrap"),
  btnClearSubHistory: document.getElementById("btn-clear-sub-history"),
  subHistoryList: document.getElementById("sub-history-list"),
  subDetailView: document.getElementById("sub-detail-view"),
  subDetailBanner: document.getElementById("sub-detail-banner"),
  subDetailBannerIcon: document.getElementById("sub-detail-banner-icon"),
  subDetailBannerTitle: document.getElementById("sub-detail-banner-title"),
  subDetailBannerSubtitle: document.getElementById("sub-detail-banner-subtitle"),
  subDetailVerdict: document.getElementById("sub-detail-verdict"),
  subDetailCounter: document.getElementById("sub-detail-counter"),
  subDetailMetrics: document.getElementById("sub-detail-metrics"),
  subDetailRuntime: document.getElementById("sub-detail-runtime"),
  subDetailMemory: document.getElementById("sub-detail-memory"),
  subDetailCeBox: document.getElementById("sub-detail-ce-box"),
  subDetailCeText: document.getElementById("sub-detail-ce-text"),
  btnCopySubCe: document.getElementById("btn-copy-sub-ce"),
  subDetailInspector: document.getElementById("sub-detail-inspector"),
  subDetailPillsRow: document.getElementById("sub-detail-pills-row"),
  subDetailPillsLabel: document.getElementById("sub-detail-pills-label"),
  subDetailPills: document.getElementById("sub-detail-pills"),
  subDetailStderrGroup: document.getElementById("sub-detail-stderr-group"),
  subDetailStderrLabel: document.getElementById("sub-detail-stderr-label"),
  subDetailStderrText: document.getElementById("sub-detail-stderr-text"),
  btnCopySubStderr: document.getElementById("btn-copy-sub-stderr"),
  subDetailDiffGroup: document.getElementById("sub-detail-diff-group"),
  subDetailDiffText: document.getElementById("sub-detail-diff-text"),
  subDetailInputGroup: document.getElementById("sub-detail-input-group"),
  subDetailInputText: document.getElementById("sub-detail-input-text"),
  btnCopySubInput: document.getElementById("btn-copy-sub-input"),
  subDetailOutputGroup: document.getElementById("sub-detail-output-group"),
  subDetailOutputLabel: document.getElementById("sub-detail-output-label"),
  subDetailOutputText: document.getElementById("sub-detail-output-text"),
  btnCopySubOutput: document.getElementById("btn-copy-sub-output"),
  subDetailExpectedGroup: document.getElementById("sub-detail-expected-group"),
  subDetailExpectedText: document.getElementById("sub-detail-expected-text"),
  btnCopySubExpected: document.getElementById("btn-copy-sub-expected"),
  subDetailAllWrapper: document.getElementById("sub-detail-all-wrapper"),
  subDetailAllList: document.getElementById("sub-detail-all-list"),
  subDetailCodeGroup: document.getElementById("sub-detail-code-group"),
  subDetailCodeLabel: document.getElementById("sub-detail-code-label"),
  subDetailCodeText: document.getElementById("sub-detail-code-text"),
  btnLoadSubCode: document.getElementById("btn-load-sub-code"),
  btnCommandPalette: document.getElementById("btn-command-palette"),
  btnOpenVisualizer: document.getElementById("btn-open-visualizer"),
  snippetSelect: document.getElementById("snippet-select"),
  snippetsModal: document.getElementById("snippets-modal"),
  btnCloseSnippetsModal: document.getElementById("btn-close-snippets-modal"),
  btnCloseSnippetsDone: document.getElementById("btn-close-snippets-done"),
  snippetsSearchInput: document.getElementById("snippets-search-input"),
  btnNewSnippet: document.getElementById("btn-new-snippet"),
  snippetsList: document.getElementById("snippets-list"),
  snippetTitleInput: document.getElementById("snippet-title-input"),
  snippetLangSelect: document.getElementById("snippet-lang-select"),
  snippetCategoryInput: document.getElementById("snippet-category-input"),
  snippetCodeEditor: document.getElementById("snippet-code-editor"),
  btnDeleteSnippet: document.getElementById("btn-delete-snippet"),
  btnInsertSnippetModal: document.getElementById("btn-insert-snippet-modal"),
  btnSaveSnippet: document.getElementById("btn-save-snippet"),
  snippetsModalStatus: document.getElementById("snippets-modal-status"),
  snippetsCountNote: document.getElementById("snippets-count-note"),
  snippetsImportFile: document.getElementById("snippets-import-file"),
  btnImportSnippets: document.getElementById("btn-import-snippets"),
  btnExportSnippets: document.getElementById("btn-export-snippets"),
  btnCopySubmitExt: document.getElementById("btn-copy-submit-ext"),
  btnExportSolved: document.getElementById("btn-export-solved"),
  visualizerModal: document.getElementById("visualizer-modal"),
  visualizerIframe: document.getElementById("visualizer-iframe"),
  btnCloseVisualizerModal: document.getElementById("btn-close-visualizer-modal"),
  btnOpenVisualizerTab: document.getElementById("btn-open-visualizer-tab"),
  vizTabBtns: Array.from(document.querySelectorAll("[data-viz-tab]")),
  commandPaletteModal: document.getElementById("command-palette-modal"),
  cmdPaletteInput: document.getElementById("cmd-palette-input"),
  cmdPaletteResults: document.getElementById("cmd-palette-results"),
  btnCopySubCode: document.getElementById("btn-copy-sub-code"),
  btnOpenCeLeft: document.getElementById("btn-open-ce-left"),
  btnOpenDiagLeft: document.getElementById("btn-open-diag-left"),
  btnOpenCustomLeft: document.getElementById("btn-open-custom-left"),

  // Right Column (Workspace)
  workspaceRight: document.getElementById("workspace-right"),
  paneEditor: document.getElementById("pane-editor"),
  langSelect: document.getElementById("lang-select"),
  refSubmissionSelect: document.getElementById("ref-submission-select"),
  chkAutoSync: document.getElementById("chk-auto-sync"),
  refBanner: document.getElementById("ref-banner"),
  btnCopyToWorkspace: document.getElementById("btn-copy-to-workspace"),
  btnReturnWorkspace: document.getElementById("btn-return-workspace"),
  filePathDisplay: document.getElementById("file-path-display"),
  saveIndicator: document.getElementById("save-indicator"),
  btnCopyPath: document.getElementById("btn-copy-path"),
  btnOpenVscode: document.getElementById("btn-open-vscode"),
  btnOpenExplorer: document.getElementById("btn-open-explorer"),
  btnSaveCode: document.getElementById("btn-save-code"),
  btnResetBlank: document.getElementById("btn-reset-blank"),
  btnRestoreOriginal: document.getElementById("btn-restore-original"),

  // Zoom Controls
  btnZoomIn: document.getElementById("btn-zoom-in"),
  btnZoomOut: document.getElementById("btn-zoom-out"),
  btnZoomReset: document.getElementById("btn-zoom-reset"),
  zoomLevelText: document.getElementById("zoom-level-text"),
  btnToggleWrap: document.getElementById("btn-toggle-wrap"),
  editorBody: document.getElementById("editor-body"),

  editorContainer: document.getElementById("editor-container"),
  editorFallback: document.getElementById("editor-fallback"),
  editorDropzone: document.getElementById("editor-dropzone"),
  resizerConsole: document.getElementById("resizer-console"),

  // Lower Section (Testing Console)
  paneConsole: document.getElementById("pane-console"),
  btnToggleConsole: document.getElementById("btn-toggle-console"),
  btnMinimizeConsole: document.getElementById("btn-minimize-console"),
  compareModeSelect: document.getElementById("compare-mode-select"),
  btnOpenChecker: document.getElementById("btn-open-checker"),
  checkerActiveDot: document.getElementById("checker-active-dot"),
  consoleChevronIcon: document.getElementById("console-chevron-icon"),
  btnRunSamples: document.getElementById("btn-run-samples"),
  btnJudgeAll: document.getElementById("btn-judge-all"),
  btnStopJudge: document.getElementById("btn-stop-judge"),
  chkFailFast: document.getElementById("chk-fail-fast"),
  viewTabs: document.querySelectorAll(".pane-console .console-tabs .view-tab"),
  viewVerdicts: document.getElementById("view-verdicts"),
  viewSamples: document.getElementById("view-samples"),
  viewCustom: document.getElementById("view-custom"),
  sampleEditedDot: document.getElementById("sample-edited-dot"),

  // Sample Test Cases Editor View
  sampleEmptyState: document.getElementById("sample-empty-state"),
  sampleEditorWrap: document.getElementById("sample-editor-wrap"),
  sampleCasePills: document.getElementById("sample-case-pills"),
  sampleEditedBadge: document.getElementById("sample-edited-badge"),
  sampleSaveIndicator: document.getElementById("sample-save-indicator"),
  btnResetSample: document.getElementById("btn-reset-sample"),
  btnResetAllSamples: document.getElementById("btn-reset-all-samples"),
  btnSaveSample: document.getElementById("btn-save-sample"),
  btnRunEditedSamples: document.getElementById("btn-run-edited-samples"),
  sampleDescNote: document.getElementById("sample-desc-note"),
  sampleTruncatedNote: document.getElementById("sample-truncated-note"),
  sampleEditInput: document.getElementById("sample-edit-input"),
  sampleEditExpected: document.getElementById("sample-edit-expected"),

  // Judge Verdicts View
  progressBar: document.getElementById("judge-progress-bar"),
  progressStageText: document.getElementById("progress-stage-text"),
  progressCountText: document.getElementById("progress-count-text"),
  progressFill: document.getElementById("progress-fill"),
  judgeEmptyState: document.getElementById("judge-empty-state"),

  // LeetCode Result View
  leetcodeResultView: document.getElementById("leetcode-result-view"),
  lcVerdictBannerCard: document.getElementById("lc-verdict-banner-card"),
  lcBannerIcon: document.getElementById("lc-banner-icon"),
  lcBannerTitle: document.getElementById("lc-banner-title"),
  lcBannerSubtitle: document.getElementById("lc-banner-subtitle"),
  lcBannerReviewStrip: document.getElementById("lc-banner-review-strip"),
  lcBannerReviewLabel: document.getElementById("lc-banner-review-label"),
  btnBannerChecklist: document.getElementById("btn-banner-checklist"),
  lcPracticeSubmitBar: document.getElementById("lc-practice-submit-bar"),
  btnSubmitExternal: document.getElementById("btn-submit-external"),
  btnVerifyCfVerdict: document.getElementById("btn-verify-cf-verdict"),
  btnStressVsOriginal: document.getElementById("btn-stress-vs-original"),
  practiceSubmitMsg: document.getElementById("practice-submit-msg"),
  problemStatusPill: document.getElementById("problem-status-pill"),
  lcVerdictTitle: document.getElementById("lc-verdict-title"),
  lcPassedCounter: document.getElementById("lc-passed-counter"),
  lcMetricsRow: document.getElementById("lc-metrics-row"),
  lcRuntimeVal: document.getElementById("lc-runtime-val"),
  lcMemoryVal: document.getElementById("lc-memory-val"),
  lcCompileErrorBox: document.getElementById("lc-compile-error-box"),
  lcCompileErrorText: document.getElementById("lc-compile-error-text"),
  lcTestcaseInspector: document.getElementById("lc-testcase-inspector"),
  lcTabsLabel: document.getElementById("lc-tabs-label"),
  lcCasePills: document.getElementById("lc-case-pills"),
  lcInputContent: document.getElementById("lc-input-content"),
  lcActualLabel: document.getElementById("lc-actual-label"),
  lcActualContent: document.getElementById("lc-actual-content"),
  lcExpectedGroup: document.getElementById("lc-expected-group"),
  lcExpectedContent: document.getElementById("lc-expected-content"),
  lcDiagGroup: document.getElementById("lc-diag-group"),
  lcDiagLabel: document.getElementById("lc-diag-label"),
  lcDiagContent: document.getElementById("lc-diag-content"),
  lcTranscriptGroup: document.getElementById("lc-transcript-group"),
  lcTranscriptContent: document.getElementById("lc-transcript-content"),

  // Custom Special Judge / Checker & Interactive Interactor Modal
  checkerModal: document.getElementById("checker-modal"),
  checkerModalTitle: document.getElementById("checker-modal-title"),
  btnCloseCheckerModal: document.getElementById("btn-close-checker-modal"),
  btnCloseCheckerCancel: document.getElementById("btn-close-checker-cancel"),
  checkerModeSelect: document.getElementById("checker-mode-select"),
  checkerLangSelect: document.getElementById("checker-lang-select"),
  checkerConventionSelect: document.getElementById("checker-convention-select"),
  btnInsertCheckerStarter: document.getElementById("btn-insert-checker-starter"),
  checkerBundledBar: document.getElementById("checker-bundled-bar"),
  checkerBundledSelect: document.getElementById("checker-bundled-select"),
  btnLoadBundledChecker: document.getElementById("btn-load-bundled-checker"),
  checkerEnabledToggle: document.getElementById("checker-enabled-toggle"),
  checkerEnabledLabel: document.getElementById("checker-enabled-label"),
  checkerEditorLabel: document.getElementById("checker-editor-label"),
  checkerFooterNote: document.getElementById("checker-footer-note"),
  checkerCodeEditor: document.getElementById("checker-code-editor"),
  checkerModalStatus: document.getElementById("checker-modal-status"),
  btnSaveChecker: document.getElementById("btn-save-checker"),
  btnCopyLcInput: document.getElementById("btn-copy-lc-input"),
  btnCopyLcOutput: document.getElementById("btn-copy-lc-output"),
  btnCopyLcExpected: document.getElementById("btn-copy-lc-expected"),
  btnToggleAllTests: document.getElementById("btn-toggle-all-tests"),
  lcAllTestsChevron: document.getElementById("lc-all-tests-chevron"),
  lcAllTestsLabel: document.getElementById("lc-all-tests-label"),
  lcAllTestsTable: document.getElementById("lc-all-tests-table"),

  // Backward compatibility fallback elements
  summaryBanner: document.getElementById("judge-summary-banner"),
  summaryVerdictBadge: document.getElementById("summary-verdict-badge"),
  metricPassed: document.getElementById("metric-passed"),
  metricTime: document.getElementById("metric-time"),
  metricMemory: document.getElementById("metric-memory"),
  filterTabs: document.querySelectorAll(".filter-tab"),
  filterAllCount: document.getElementById("filter-all-count"),
  filterFailedCount: document.getElementById("filter-failed-count"),
  filterSampleCount: document.getElementById("filter-sample-count"),
  filterSecretCount: document.getElementById("filter-secret-count"),
  testCardsList: document.getElementById("test-cards-list"),

  // Custom Input View
  customStdinInput: document.getElementById("custom-stdin-input"),
  btnRunCustom: document.getElementById("btn-run-custom"),
  btnSaveCustomTest: document.getElementById("btn-save-custom-test"),
  customOutputSection: document.getElementById("custom-output-section"),
  customVerdictBadge: document.getElementById("custom-verdict-badge"),
  customTimeVal: document.getElementById("custom-time-val"),
  customMemVal: document.getElementById("custom-mem-val"),
  customStdoutPre: document.getElementById("custom-stdout-pre"),
  customStderrBox: document.getElementById("custom-stderr-box"),
  customStderrPre: document.getElementById("custom-stderr-pre"),
  customTestsList: document.getElementById("custom-tests-list"),
  customTestsCount: document.getElementById("custom-tests-count"),
  btnRunCustomTests: document.getElementById("btn-run-custom-tests"),

  // Diff View Elements
  btnModeText: document.getElementById("btn-mode-text"),
  btnModeDiff: document.getElementById("btn-mode-diff"),
  lcWhitespaceBadges: document.getElementById("lc-whitespace-badges"),
  lcDiffEditorWrapper: document.getElementById("lc-diff-editor-wrapper"),
  lcMonacoDiffContainer: document.getElementById("lc-monaco-diff-container"),
  lcActualGroup: document.getElementById("lc-actual-group"),
  btnEditActiveSample: document.getElementById("btn-edit-active-sample"),
  btnPinActiveTest: document.getElementById("btn-pin-active-test"),

  // Stress Tester Elements
  viewStress: document.getElementById("view-stress"),
  stressRefSelect: document.getElementById("stress-ref-select"),
  stressCompareMode: document.getElementById("stress-compare-mode"),
  stressIterations: document.getElementById("stress-iterations"),
  stressSeedInput: document.getElementById("stress-seed-input"),
  btnRunStress: document.getElementById("btn-run-stress"),
  stressGeneratorPanel: document.getElementById("stress-generator-panel"),
  stressGenActiveBadge: document.getElementById("stress-gen-active-badge"),
  stressGenLang: document.getElementById("stress-gen-lang"),
  stressGenEnabled: document.getElementById("stress-gen-enabled"),
  btnInsertGenStarter: document.getElementById("btn-insert-gen-starter"),
  btnSaveGenerator: document.getElementById("btn-save-generator"),
  stressGenEditor: document.getElementById("stress-gen-editor"),
  stressGenStatus: document.getElementById("stress-gen-status"),
  stressResultsBox: document.getElementById("stress-results-box"),
  stressStatusBadge: document.getElementById("stress-status-badge"),
  stressStatusText: document.getElementById("stress-status-text"),
  stressMetaRow: document.getElementById("stress-meta-row"),
  stressMetaSeed: document.getElementById("stress-meta-seed"),
  stressMetaGen: document.getElementById("stress-meta-gen"),
  stressMetaMode: document.getElementById("stress-meta-mode"),
  btnReplayStressSeed: document.getElementById("btn-replay-stress-seed"),
  stressCounterexampleDetails: document.getElementById("stress-counterexample-details"),
  stressInputContent: document.getElementById("stress-input-content"),
  stressActualContent: document.getElementById("stress-actual-content"),
  stressExpectedGroup: document.getElementById("stress-expected-group"),
  stressExpectedContent: document.getElementById("stress-expected-content"),
  stressDiffGroup: document.getElementById("stress-diff-group"),
  stressDiffContent: document.getElementById("stress-diff-content"),
  stressTranscriptGroup: document.getElementById("stress-transcript-group"),
  stressTranscriptContent: document.getElementById("stress-transcript-content"),
  btnPinStressInput: document.getElementById("btn-pin-stress-input"),
  btnCopyStressInput: document.getElementById("btn-copy-stress-input"),
  btnCopyStressActual: document.getElementById("btn-copy-stress-actual"),
  btnCopyStressExpected: document.getElementById("btn-copy-stress-expected"),

  // Toolchain Modal
  toolchainModal: document.getElementById("toolchain-modal"),
  toolchainModalBody: document.getElementById("toolchain-modal-body"),
  btnCloseModal: document.getElementById("btn-close-modal"),
  btnRefreshToolchains: document.getElementById("btn-refresh-toolchains"),

  // Full Output Modal
  fullOutputModal: document.getElementById("full-output-modal"),
  fullOutputTitle: document.getElementById("full-output-title"),
  fullOutputText: document.getElementById("full-output-text"),
  btnCloseFullOutput: document.getElementById("btn-close-full-output"),
  btnCopyFullOutput: document.getElementById("btn-copy-full-output"),
};

// Aliases for backward compatibility
elements.paneJudge = elements.paneConsole;
elements.resizerLeft = elements.resizerCols;
elements.resizerRight = elements.resizerConsole;

// =====================================================================
// Helper Utilities
// =====================================================================

function refreshIcons() {
  if (window.lucide && typeof window.lucide.createIcons === "function") {
    window.lucide.createIcons();
  }
}

function getEditorCode() {
  if (state.monacoEditor) {
    return state.monacoEditor.getValue();
  }
  return elements.editorFallback.value;
}

function normalizeSupportedLang(lang) {
  const key = (lang || "python").toLowerCase().trim();
  if (key === "java") return "java";
  if (key === "cpp" || key === "c++") return "cpp";
  return "python";
}

function toMonacoLang(lang) {
  const norm = normalizeSupportedLang(lang);
  if (norm === "cpp") return "cpp";
  if (norm === "java") return "java";
  return "python";
}

function setEditorCode(code, lang = state.activeLang) {
  if (state.monacoEditor) {
    state.monacoEditor.setValue(code || "");
    const monacoLang = toMonacoLang(lang);
    const model = state.monacoEditor.getModel();
    if (model && window.monaco) {
      window.monaco.editor.setModelLanguage(model, monacoLang);
    }
  } else {
    elements.editorFallback.value = code || "";
  }
  setDirty(false);
}

function setDirty(isDirty) {
  state.isDirty = isDirty;
  if (isDirty) {
    elements.saveIndicator.textContent = "Unsaved";
    elements.saveIndicator.classList.add("dirty");
  } else {
    elements.saveIndicator.textContent = "Saved";
    elements.saveIndicator.classList.remove("dirty");
  }
}

function getVerdictClass(verdict) {
  const v = (verdict || "").toUpperCase();
  if (v === "AC") return "verdict-ac";
  if (v === "WA") return "verdict-wa";
  if (v === "TLE") return "verdict-tle";
  if (v === "MLE") return "verdict-mle";
  if (v === "RE") return "verdict-re";
  if (v === "CE") return "verdict-ce";
  return "verdict-empty";
}

// =====================================================================
// Workspace Zoom Controller & Font Sizing
// =====================================================================

const BASE_FONT_SIZE = 16;
const MIN_FONT_SIZE = 10;
const MAX_FONT_SIZE = 36;

function computeEditorLineHeight(fontSize) {
  return Math.round((Number(fontSize) || BASE_FONT_SIZE) * 1.75);
}

function updateZoomUI(fontSize) {
  if (elements.zoomLevelText) {
    const pct = Math.round((fontSize / BASE_FONT_SIZE) * 100);
    elements.zoomLevelText.textContent = `${pct}%`;
  }
  localStorage.setItem("obsidian_editor_font_size_v2", fontSize);

  if (elements.editorFallback) {
    elements.editorFallback.style.fontSize = `${fontSize}px`;
    elements.editorFallback.style.lineHeight = "1.75";
  }
  if (state.monacoDiffEditor) {
    try {
      const diffFontSize = Math.max(10, fontSize - 1.5);
      state.monacoDiffEditor.updateOptions({
        fontSize: diffFontSize,
        lineHeight: computeEditorLineHeight(diffFontSize),
      });
    } catch (e) {}
  }
}

function setEditorFontSize(newSize) {
  const clamped = Math.max(MIN_FONT_SIZE, Math.min(MAX_FONT_SIZE, newSize));
  state.editorFontSize = clamped;
  if (state.monacoEditor) {
    state.monacoEditor.updateOptions({
      fontSize: clamped,
      lineHeight: computeEditorLineHeight(clamped),
    });
  }
  updateZoomUI(clamped);
}

function zoomIn() {
  setEditorFontSize((state.editorFontSize || BASE_FONT_SIZE) + 1);
}

function zoomOut() {
  setEditorFontSize((state.editorFontSize || BASE_FONT_SIZE) - 1);
}

function zoomReset() {
  setEditorFontSize(BASE_FONT_SIZE);
}

function getActiveStatementUrl(
  contestId = state.activeContestId,
  problemId = state.activeProblemId,
  { embedded = false } = {}
) {
  if (!contestId || !problemId) return "about:blank";
  const base = `/api/problems/${encodeURIComponent(contestId)}/${encodeURIComponent(problemId)}/statement`;
  const params = [];
  if (state.statementFormat === "pdf") {
    params.push("format=pdf");
  } else {
    const meta = typeof getThemeMeta === "function" ? getThemeMeta(state.theme) : null;
    if (meta && meta.isLight) params.push("theme=light");
  }
  if (embedded) params.push("embed=1");
  return params.length > 0 ? `${base}?${params.join("&")}` : base;
}

function updateStatementViewer() {
  const problem = state.activeProblem;
  if (!problem || (!problem.has_statement && !problem.has_pdf)) {
    if (elements.btnTogglePdf) {
      elements.btnTogglePdf.style.display = "none";
    }
    elements.pdfViewer.src = "about:blank";
    elements.pdfViewer.style.display = "none";
    elements.pdfFallback.style.display = "flex";
    return;
  }

  const hasAlternatePdf = Boolean(problem.has_pdf && problem.statement_type !== "pdf");
  if (!hasAlternatePdf && state.statementFormat === "pdf") {
    state.statementFormat = "auto";
  }

  if (elements.btnTogglePdf) {
    elements.btnTogglePdf.style.display = hasAlternatePdf ? "inline-flex" : "none";
    const isPdfMode = state.statementFormat === "pdf";
    elements.btnTogglePdf.classList.toggle("active", isPdfMode);
    const toggleLabel = elements.btnTogglePdf.querySelector("span");
    if (toggleLabel) {
      toggleLabel.textContent = isPdfMode ? "Dark Markdown" : "View PDF";
    } else {
      elements.btnTogglePdf.textContent = isPdfMode ? "Dark Markdown" : "View PDF";
    }
    elements.btnTogglePdf.title = isPdfMode
      ? "Switch back to unified Dark Markdown statement"
      : "View original contest PDF";
  }

  if (elements.btnOpenPdfExt) {
    elements.btnOpenPdfExt.title = (problem.is_practice && problem.external_url)
      ? "Open Problem on External Judge (New Tab)"
      : "Open Statement in New Tab";
  }

  if (elements.pdfViewer) {
    const isPdfMode = state.statementFormat === "pdf" || problem.statement_type === "pdf";
    if (isPdfMode) {
      elements.pdfViewer.removeAttribute("sandbox");
    } else {
      elements.pdfViewer.setAttribute("sandbox", "allow-scripts allow-popups allow-popups-to-escape-sandbox");
    }
  }
  elements.pdfViewer.src = getActiveStatementUrl(state.activeContestId, state.activeProblemId, { embedded: true });
  elements.pdfViewer.style.display = "block";
  elements.pdfFallback.style.display = "none";
  if (elements.pdfViewer && !elements.pdfViewer._themeHookAttached) {
    elements.pdfViewer._themeHookAttached = true;
    elements.pdfViewer.addEventListener("load", () => syncStatementIframeTheme());
  }
}

// =====================================================================
// Word Wrap Controller
// =====================================================================

function applyWordWrap(enable) {
  state.isWordWrap = enable;
  localStorage.setItem("local_cp_word_wrap", enable ? "true" : "false");

  if (elements.btnToggleWrap) {
    elements.btnToggleWrap.classList.toggle("active", enable);
    elements.btnToggleWrap.title = enable ? "Disable Word Wrap (Alt + Z)" : "Enable Word Wrap (Alt + Z)";
  }

  const wrapOption = enable ? "on" : "off";
  if (state.monacoEditor) {
    state.monacoEditor.updateOptions({ wordWrap: wrapOption });
  }
  if (state.monacoDiffEditor) {
    try {
      state.monacoDiffEditor.updateOptions({ wordWrap: wrapOption });
    } catch (e) {}
  }
  if (elements.editorFallback) {
    elements.editorFallback.style.whiteSpace = enable ? "pre-wrap" : "pre";
    elements.editorFallback.wrap = enable ? "soft" : "off";
  }
}

function toggleWordWrap() {
  applyWordWrap(!state.isWordWrap);
}

// =====================================================================
// Monaco Editor Loader & Fallback
// =====================================================================

function initMonacoEditor() {
  if (window.require) {
    window.require.config({
      paths: { vs: "/static/vendor/monaco/vs" },
    });
    window.require(["vs/editor/editor.main"], function () {
      registerMonacoThemes();
      const activeThemeMeta = getThemeMeta(state.theme);

      state.monacoEditor = window.monaco.editor.create(elements.editorContainer, {
        value: "",
        language: "python",
        theme: activeThemeMeta.monaco,
        automaticLayout: true,
        fontFamily: "'JetBrains Mono', 'Cascadia Code', Consolas, monospace",
        fontSize: state.editorFontSize || BASE_FONT_SIZE,
        lineHeight: computeEditorLineHeight(state.editorFontSize || BASE_FONT_SIZE),
        mouseWheelZoom: true,
        wordWrap: state.isWordWrap ? "on" : "off",
        lineNumbersMinChars: 3,
        minimap: { enabled: false },
        scrollBeyondLastLine: false,
        padding: { top: 10, bottom: 10 },
        renderLineHighlight: "line",
        tabSize: 4,
        insertSpaces: true,
      });

      state.monacoEditor.onDidChangeModelContent(() => {
        if (!state.isReferenceMode) {
          setDirty(true);
        }
      });

      // Synchronize Zoom UI when editor font size changes (e.g. via Ctrl+MouseWheel)
      state.monacoEditor.onDidChangeConfiguration((e) => {
        if (e.hasChanged(window.monaco.editor.EditorOption.fontSize)) {
          const currentSize = state.monacoEditor.getOption(window.monaco.editor.EditorOption.fontSize);
          const targetLineHeight = computeEditorLineHeight(currentSize);
          const currentLineHeight = state.monacoEditor.getOption(window.monaco.editor.EditorOption.lineHeight);
          if (currentLineHeight !== targetLineHeight) {
            state.monacoEditor.updateOptions({ lineHeight: targetLineHeight });
          }
          state.editorFontSize = currentSize;
          updateZoomUI(currentSize);
        }
      });

      // Initialize Side-by-Side Monaco Diff Editor
      if (elements.lcMonacoDiffContainer) {
        const diffFontSize = Math.max(10, (state.editorFontSize || BASE_FONT_SIZE) - 1.5);
        state.monacoDiffEditor = window.monaco.editor.createDiffEditor(elements.lcMonacoDiffContainer, {
          theme: activeThemeMeta.monaco,
          automaticLayout: true,
          fontFamily: "'JetBrains Mono', 'Cascadia Code', Consolas, monospace",
          fontSize: diffFontSize,
          lineHeight: computeEditorLineHeight(diffFontSize),
          readOnly: true,
          renderSideBySide: true,
          wordWrap: state.isWordWrap ? "on" : "off",
          scrollBeyondLastLine: false,
          minimap: { enabled: false },
          lineNumbersMinChars: 2,
        });
      }

      // Register Monaco Editor Keyboard Shortcuts
      // Ctrl + ' (or Cmd + ') to Run Samples
      state.monacoEditor.addCommand(window.monaco.KeyMod.CtrlCmd | window.monaco.KeyCode.Quote, () => {
        startJudging("sample");
      });
      // Ctrl + Enter (or Cmd + Enter) to Judge All
      state.monacoEditor.addCommand(window.monaco.KeyMod.CtrlCmd | window.monaco.KeyCode.Enter, () => {
        startJudging("all");
      });
      // Ctrl + S (or Cmd + S) to Save Code
      state.monacoEditor.addCommand(window.monaco.KeyMod.CtrlCmd | window.monaco.KeyCode.KeyS, () => {
        saveCodeToDisk();
      });
      // Alt + Z to Toggle Word Wrap
      state.monacoEditor.addCommand(window.monaco.KeyMod.Alt | window.monaco.KeyCode.KeyZ, () => {
        toggleWordWrap();
      });

      state.isMonacoReady = true;
      elements.editorFallback.style.display = "none";
      elements.editorContainer.style.display = "block";
      updateZoomUI(state.editorFontSize || BASE_FONT_SIZE);
      applyWordWrap(state.isWordWrap);

      // Load initial code if already fetched
      if (state.activeProblem) {
        loadActiveCode();
      }
    }, function () {
      enableFallbackEditor();
    });

    // Fallback timer if local AMD bundle fails to initialize
    setTimeout(() => {
      if (!state.isMonacoReady) {
        enableFallbackEditor();
      }
    }, 4000);
  } else {
    enableFallbackEditor();
  }
}

function enableFallbackEditor() {
  elements.editorContainer.style.display = "none";
  elements.editorFallback.style.display = "block";
  updateZoomUI(state.editorFontSize || BASE_FONT_SIZE);

  elements.editorFallback.addEventListener("input", () => {
    if (!state.isReferenceMode) {
      setDirty(true);
    }
  });

  // Tab key inserts 4 spaces & handle keyboard shortcuts in fallback textarea
  elements.editorFallback.addEventListener("keydown", (e) => {
    if (e.key === "Tab") {
      e.preventDefault();
      const start = elements.editorFallback.selectionStart;
      const end = elements.editorFallback.selectionEnd;
      elements.editorFallback.value =
        elements.editorFallback.value.substring(0, start) +
        "    " +
        elements.editorFallback.value.substring(end);
      elements.editorFallback.selectionStart = elements.editorFallback.selectionEnd = start + 4;
      setDirty(true);
    }
    // Ctrl + ' to Run Samples
    if ((e.ctrlKey || e.metaKey) && (e.key === "'" || e.code === "Quote")) {
      e.preventDefault();
      startJudging("sample");
    }
    // Ctrl + Enter to Judge All
    if ((e.ctrlKey || e.metaKey) && (e.key === "Enter" || e.code === "Enter")) {
      e.preventDefault();
      startJudging("all");
    }
    // Ctrl + S to Save
    if ((e.ctrlKey || e.metaKey) && e.key === "s") {
      e.preventDefault();
      saveCodeToDisk();
    }
  });
}

// Problem Status (Solved vs Failed Attempt) Helpers
function loadAllProblemStatusesFromLocal() {
  try {
    const scopedRaw = localStorage.getItem(`localcp_problem_statuses_map_${getActiveScopeKey()}`);
    if (scopedRaw) {
      const parsed = JSON.parse(scopedRaw);
      if (parsed && typeof parsed === "object") {
        state.allProblemStatuses = parsed;
        return;
      }
    }
  } catch (e) {}
  state.allProblemStatuses = {};
}

function loadProblemStatuses() {
  if (!state.activeContestId) return;
  if (state.allProblemStatuses && state.allProblemStatuses[state.activeContestId]) {
    state.problemStatuses = { ...state.allProblemStatuses[state.activeContestId] };
    return;
  }
  try {
    const legacy = localStorage.getItem(`localcp_problem_statuses_${state.activeContestId}`);
    if (!state.authUser && legacy) {
      state.problemStatuses = JSON.parse(legacy) || {};
      return;
    }
  } catch (e) {}
  state.problemStatuses = {};
}

function saveProblemStatuses() {
  if (!state.activeContestId) return;
  try {
    if (!state.allProblemStatuses || typeof state.allProblemStatuses !== "object") {
      state.allProblemStatuses = {};
    }
    state.allProblemStatuses[state.activeContestId] = { ...state.problemStatuses };
    localStorage.setItem(
      `localcp_problem_statuses_map_${getActiveScopeKey()}`,
      JSON.stringify(state.allProblemStatuses)
    );
    if (!state.authUser) {
      localStorage.setItem(`localcp_problem_statuses_${state.activeContestId}`, JSON.stringify(state.problemStatuses));
    }
    scheduleUserStateSave();
  } catch (e) {}
}

function updateProblemStatusPill() {
  if (!elements.problemStatusPill) return;
  if (!state.activeProblemId) {
    elements.problemStatusPill.style.display = "none";
    return;
  }
  elements.problemStatusPill.style.display = "inline-flex";
  const stat = state.problemStatuses[state.activeProblemId];
  const isChecked = isProblemCheckedInChecklist(state.activeContestId, state.activeProblemId);
  if (stat && stat.verdict === "AC" && isChecked) {
    elements.problemStatusPill.className = "problem-status-pill status-solved";
    elements.problemStatusPill.textContent = "Solved (AC) ✓";
  } else if (isChecked) {
    elements.problemStatusPill.className = "problem-status-pill status-solved";
    elements.problemStatusPill.textContent = "Completed ✓";
  } else if (stat && stat.verdict && stat.verdict !== "AC") {
    elements.problemStatusPill.className = "problem-status-pill status-failed";
    elements.problemStatusPill.textContent = `Wrong Attempt (${stat.verdict}) ✕`;
  } else {
    elements.problemStatusPill.className = "problem-status-pill status-unsolved";
    elements.problemStatusPill.textContent = "Not Attempted";
  }
}

// =====================================================================
// Persistent Contest & Problem Completion Checklist
// =====================================================================

function getChecklistStorageKey() {
  return `localcp_checklist_${getActiveScopeKey()}`;
}

function getStoredStatusesForContest(contestId) {
  if (!contestId) return {};
  if (contestId === state.activeContestId && state.problemStatuses) {
    return state.problemStatuses;
  }
  if (state.allProblemStatuses && state.allProblemStatuses[contestId]) {
    return state.allProblemStatuses[contestId];
  }
  if (!state.authUser) {
    try {
      const raw = localStorage.getItem(`localcp_problem_statuses_${contestId}`);
      return raw ? JSON.parse(raw) : {};
    } catch (e) {}
  }
  return {};
}

function loadChecklistLocal() {
  try {
    const raw = localStorage.getItem(getChecklistStorageKey());
    if (raw) {
      const parsed = JSON.parse(raw);
      if (parsed && typeof parsed === "object") {
        state.checklist = {
          contests: parsed.contests && typeof parsed.contests === "object" ? parsed.contests : {},
          updated_at: Number(parsed.updated_at || 0),
        };
        return;
      }
    }
  } catch (e) {}
  state.checklist = { contests: {}, updated_at: 0 };
}

let _checklistSaveTimer = null;
let _checklistPendingSync = false;

function saveChecklist({ syncServer = true, keepalive = false } = {}) {
  if (!keepalive) {
    state.checklist.updated_at = Date.now();
  }
  try {
    localStorage.setItem(getChecklistStorageKey(), JSON.stringify(state.checklist));
  } catch (e) {}

  if (!syncServer) return;
  _checklistPendingSync = true;
  const doPut = () => {
    _checklistPendingSync = false;
    fetch("/api/checklist", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(state.checklist),
      keepalive,
    }).catch(() => {});
  };
  if (keepalive) {
    if (_checklistSaveTimer) clearTimeout(_checklistSaveTimer);
    doPut();
    return;
  }
  if (_checklistSaveTimer) clearTimeout(_checklistSaveTimer);
  _checklistSaveTimer = setTimeout(doPut, 120);
}

async function syncChecklistWithServer() {
  try {
    const res = await fetch("/api/checklist");
    if (!res.ok) return;
    const remote = await res.json();
    const remoteTs = Number((remote && remote.updated_at) || 0);
    const localTs = Number(state.checklist.updated_at || 0);
    const hasRemoteData = remote && remote.contests && typeof remote.contests === "object" && Object.keys(remote.contests).length > 0;
    const hasLocalData = state.checklist.contests && typeof state.checklist.contests === "object" && Object.keys(state.checklist.contests).length > 0;

    if (hasRemoteData && (remoteTs >= localTs || !hasLocalData)) {
      state.checklist = {
        contests: remote.contests,
        updated_at: remoteTs,
      };
      try {
        localStorage.setItem(getChecklistStorageKey(), JSON.stringify(state.checklist));
      } catch (e) {}
    } else if (localTs > 0 && localTs > remoteTs) {
      saveChecklist({ syncServer: true });
    }
  } catch (e) {}
  hydrateChecklistFromExistingProgress();
  updateContestChecklistUI();
}

function isProblemCheckedInChecklist(contestId, problemId) {
  if (!contestId || !problemId) return false;
  const cEntry = state.checklist.contests && state.checklist.contests[contestId];
  const pEntry = cEntry && cEntry.problems && cEntry.problems[problemId];
  if (pEntry && typeof pEntry.checked === "boolean") {
    return pEntry.checked;
  }
  const statuses = getStoredStatusesForContest(contestId);
  if (statuses[problemId] && statuses[problemId].verdict === "AC") {
    return true;
  }
  const histKey = `${contestId}/${problemId}`;
  const hist = state.submissionHistoryMap && state.submissionHistoryMap[histKey];
  if (Array.isArray(hist) && hist.some((item) => item && item.suite === "all" && item.verdict === "AC")) {
    return true;
  }
  return false;
}

function getContestChecklistStats(contestMeta) {
  if (!contestMeta || !Array.isArray(contestMeta.problems)) {
    return { total: 0, checked: 0, isCompleted: false };
  }
  const total = contestMeta.problems.length;
  let checked = 0;
  contestMeta.problems.forEach((p) => {
    if (isProblemCheckedInChecklist(contestMeta.contest_id, p.problem_id)) {
      checked++;
    }
  });
  return {
    total,
    checked,
    isCompleted: total > 0 && checked >= total,
  };
}

function hydrateChecklistFromExistingProgress() {
  if (!Array.isArray(state.contests) || state.contests.length === 0) return;
  let changed = false;
  state.contests.forEach((c) => {
    const statuses = getStoredStatusesForContest(c.contest_id);
    if (!state.checklist.contests[c.contest_id]) {
      state.checklist.contests[c.contest_id] = { problems: {}, completedAt: null };
    }
    const cEntry = state.checklist.contests[c.contest_id];
    if (!cEntry.problems || typeof cEntry.problems !== "object") cEntry.problems = {};

    (c.problems || []).forEach((p) => {
      const existing = cEntry.problems[p.problem_id];
      if (existing && typeof existing.checked === "boolean") return;
      const histKey = `${c.contest_id}/${p.problem_id}`;
      const hist = state.submissionHistoryMap && state.submissionHistoryMap[histKey];
      const hasAc =
        (statuses[p.problem_id] && statuses[p.problem_id].verdict === "AC") ||
        (Array.isArray(hist) && hist.some((it) => it && it.suite === "all" && it.verdict === "AC"));
      if (hasAc) {
        cEntry.problems[p.problem_id] = { checked: true, source: "ac", updatedAt: Date.now() };
        changed = true;
      }
    });

    const stats = getContestChecklistStats(c);
    if (stats.isCompleted && !cEntry.completedAt) {
      cEntry.completedAt = Date.now();
      changed = true;
    } else if (!stats.isCompleted && cEntry.completedAt) {
      cEntry.completedAt = null;
      changed = true;
    }
  });

  if (changed) {
    saveChecklist({ syncServer: true });
  }
}

function setProblemChecklistState(contestId, problemId, checked, source = "manual") {
  if (!contestId || !problemId) return { justCompletedContest: false, stats: { total: 0, checked: 0, isCompleted: false } };
  const contestMeta = (state.contests || []).find((c) => c.contest_id === contestId)
    || (state.contestMeta && state.contestMeta.contest_id === contestId ? state.contestMeta : null);
  const prevStats = contestMeta ? getContestChecklistStats(contestMeta) : { isCompleted: false };

  if (!state.checklist.contests[contestId] || typeof state.checklist.contests[contestId] !== "object") {
    state.checklist.contests[contestId] = { problems: {}, completedAt: null };
  }
  const cEntry = state.checklist.contests[contestId];
  if (!cEntry.problems || typeof cEntry.problems !== "object") cEntry.problems = {};

  cEntry.problems[problemId] = {
    checked: Boolean(checked),
    source,
    updatedAt: Date.now(),
  };

  const nextStats = contestMeta ? getContestChecklistStats(contestMeta) : { total: 0, checked: 0, isCompleted: false };
  if (nextStats.isCompleted) {
    if (!cEntry.completedAt) cEntry.completedAt = Date.now();
  } else {
    cEntry.completedAt = null;
  }

  saveChecklist({ syncServer: true });
  updateContestChecklistUI();
  if (contestId === state.activeContestId) {
    if (state.contestMeta && state.contestMeta.problems) {
      renderProblemTabs(state.contestMeta.problems);
    }
    updateProblemStatusPill();
  }

  return {
    justCompletedContest: Boolean(!prevStats.isCompleted && nextStats.isCompleted),
    stats: nextStats,
  };
}

function refreshContestSelectorLabels() {
  if (!elements.contestSelect || !Array.isArray(state.contests)) return;
  const byId = new Map(state.contests.map((c) => [c.contest_id, c]));
  Array.from(elements.contestSelect.options).forEach((opt) => {
    const c = byId.get(opt.value);
    if (!c) return;
    const stats = getContestChecklistStats(c);
    if (stats.isCompleted) {
      opt.textContent = `✓ ${c.title} (${stats.checked}/${stats.total})`;
    } else if (stats.checked > 0) {
      opt.textContent = `${c.title} (${stats.checked}/${stats.total})`;
    } else {
      opt.textContent = c.title;
    }
  });
}

function updateContestChecklistUI() {
  const activeContest = state.contestMeta || (state.contests || []).find((c) => c.contest_id === state.activeContestId);
  const stats = getContestChecklistStats(activeContest);

  if (elements.btnContestChecklist && elements.contestChecklistBadge) {
    elements.btnContestChecklist.classList.toggle("completed", stats.isCompleted);
    elements.btnContestChecklist.classList.toggle("partial", !stats.isCompleted && stats.checked > 0);
    elements.contestChecklistBadge.textContent = stats.total > 0 ? `${stats.checked}/${stats.total}` : "0/0";
    if (elements.contestChecklistIcon) {
      elements.contestChecklistIcon.setAttribute("data-lucide", stats.isCompleted ? "check-circle-2" : "list-checks");
    }
    const cTitle = activeContest ? activeContest.title : "Contest";
    elements.btnContestChecklist.title = stats.isCompleted
      ? `${cTitle}: All ${stats.total}/${stats.total} completed ✓ (Click to open Checklist)`
      : `${cTitle}: ${stats.checked}/${stats.total} questions checked (Click to open Checklist)`;
  }

  refreshContestSelectorLabels();
  if (elements.contestChecklistModal && elements.contestChecklistModal.style.display === "flex") {
    renderContestChecklistModal();
  }
  refreshIcons();
}

function getReviewKey(contestId, problemId) {
  return `${contestId || ""}::${problemId || ""}`;
}

function findProblemMetaInContests(contestId, problemId) {
  const contests = Array.isArray(state.contests) ? state.contests : [];
  const c = contests.find((item) => item.contest_id === contestId);
  const p = c && Array.isArray(c.problems) ? c.problems.find((prob) => prob.problem_id === problemId) : null;
  return { contest: c || null, problem: p || null };
}

function computeSm2NextState(existing, quality) {
  const q = Math.max(0, Math.min(5, Number(quality) || 4));
  const prevReps = existing && Number.isFinite(Number(existing.repetitions)) ? Number(existing.repetitions) : 0;
  const prevInterval = existing && Number.isFinite(Number(existing.interval_days)) ? Number(existing.interval_days) : 0;
  const prevEf = existing && Number.isFinite(Number(existing.ease_factor)) ? Number(existing.ease_factor) : 2.5;

  const newEf = Math.max(1.3, prevEf + (0.1 - (5 - q) * (0.08 + (5 - q) * 0.02)));
  let nextReps = prevReps;
  let nextInterval = 1;
  if (q < 3) {
    nextReps = 0;
    nextInterval = 1;
  } else {
    if (prevReps === 0) {
      nextInterval = 1;
    } else if (prevReps === 1) {
      nextInterval = 6;
    } else {
      nextInterval = Math.max(1, Math.round(prevInterval * newEf));
    }
    nextReps = prevReps + 1;
  }
  const nowMs = Date.now();
  return {
    repetitions: nextReps,
    interval_days: nextInterval,
    ease_factor: Math.round(newEf * 100) / 100,
    due_at: nowMs + nextInterval * 86400 * 1000,
    last_reviewed_at: nowMs,
    last_quality: q,
  };
}

function updateReviewDueBadge() {
  const reviews = state.reviews && typeof state.reviews === "object" ? state.reviews : {};
  const nowMs = Date.now();
  let dueCount = 0;
  Object.values(reviews).forEach((entry) => {
    if (entry && Number(entry.due_at || 0) <= nowMs) {
      dueCount += 1;
    }
  });
  if (elements.reviewDueCountBadge) {
    elements.reviewDueCountBadge.textContent = dueCount > 99 ? "99+" : String(dueCount);
    elements.reviewDueCountBadge.style.display = dueCount > 0 ? "inline-flex" : "none";
  }
}

function ensureReviewEnrolledOnAc(contestId, problemId) {
  if (!contestId || !problemId) return;
  if (!state.reviews || typeof state.reviews !== "object") state.reviews = {};
  const key = getReviewKey(contestId, problemId);
  if (state.reviews[key]) return;
  const { contest, problem } = findProblemMetaInContests(contestId, problemId);
  const nowMs = Date.now();
  state.reviews[key] = {
    key,
    contest_id: contestId,
    problem_id: problemId,
    contest_title: (contest && contest.title) || contestId,
    short_name: (problem && problem.short_name) || problemId,
    title: (problem && problem.name) || problemId,
    repetitions: 1,
    interval_days: 1,
    ease_factor: 2.5,
    due_at: nowMs + 86400 * 1000,
    last_reviewed_at: nowMs,
    last_quality: 4,
    note: "",
  };
  updateReviewDueBadge();
  scheduleUserStateSave(250);
}

function rateProblemForReview(contestId, problemId, quality) {
  if (!contestId || !problemId) return;
  if (!state.reviews || typeof state.reviews !== "object") state.reviews = {};
  const key = getReviewKey(contestId, problemId);
  const existing = state.reviews[key] || null;
  const { contest, problem } = findProblemMetaInContests(contestId, problemId);
  const nextSm2 = computeSm2NextState(existing, quality);
  state.reviews[key] = {
    key,
    contest_id: contestId,
    problem_id: problemId,
    contest_title: (existing && existing.contest_title) || (contest && contest.title) || contestId,
    short_name: (existing && existing.short_name) || (problem && problem.short_name) || problemId,
    title: (existing && existing.title) || (problem && problem.name) || problemId,
    note: (existing && typeof existing.note === "string") ? existing.note : "",
    ...nextSm2,
  };
  updateReviewDueBadge();
  scheduleUserStateSave(150);
  if (
    elements.lcBannerReviewLabel &&
    state.activeContestId === contestId &&
    state.activeProblemId === problemId
  ) {
    elements.lcBannerReviewLabel.textContent = `Next Review: ${nextSm2.interval_days}d`;
  }
  if (
    elements.contestChecklistModal &&
    elements.contestChecklistModal.style.display === "flex" &&
    state.checklistFilter === "reviews"
  ) {
    renderContestChecklistModal();
  }
}

function formatReviewDueLabel(entry) {
  const diffMs = Number(entry.due_at || 0) - Date.now();
  const days = Math.round(diffMs / (86400 * 1000));
  if (diffMs <= 0) {
    const overdueDays = Math.abs(days);
    return {
      text: overdueDays > 0 ? `Overdue ${overdueDays}d` : "Due today",
      isOverdue: true,
    };
  }
  return {
    text: days <= 1 ? "In 1d" : `In ${days}d`,
    isOverdue: false,
  };
}

function renderReviewQueueModalView(query) {
  const grid = elements.contestChecklistGrid;
  if (!grid) return;
  const reviews = state.reviews && typeof state.reviews === "object" ? Object.values(state.reviews) : [];
  const filtered = query
    ? reviews.filter((r) => {
        const hay = `${r.contest_title || ""} ${r.contest_id || ""} ${r.short_name || ""} ${r.title || ""} ${r.note || ""}`.toLowerCase();
        return hay.includes(query);
      })
    : reviews.slice();

  const nowMs = Date.now();
  const dueList = filtered
    .filter((r) => Number(r.due_at || 0) <= nowMs)
    .sort((a, b) => Number(a.due_at || 0) - Number(b.due_at || 0));
  const upcomingList = filtered
    .filter((r) => Number(r.due_at || 0) > nowMs)
    .sort((a, b) => Number(a.due_at || 0) - Number(b.due_at || 0));

  if (dueList.length === 0 && upcomingList.length === 0) {
    const emptyBox = document.createElement("div");
    emptyBox.className = "custom-tests-empty";
    emptyBox.style.gridColumn = "1 / -1";
    emptyBox.textContent = query
      ? "No spaced-repetition problems match your search."
      : "No problems queued for review yet. Solve a problem (Submit AC) and rate its recall in the Verdict Banner.";
    grid.appendChild(emptyBox);
    refreshIcons();
    return;
  }

  const wrap = document.createElement("div");
  wrap.className = "review-queue-section";

  const appendGroup = (headingText, items, isDueGroup) => {
    if (!items.length) return;
    const h = document.createElement("div");
    h.className = "review-queue-heading";
    h.innerHTML = `<span>${escapeHtml(headingText)}</span><span>${items.length}</span>`;
    wrap.appendChild(h);

    items.forEach((entry) => {
      const dueMeta = formatReviewDueLabel(entry);
      const card = document.createElement("div");
      card.className = `review-card${isDueGroup ? " is-due" : ""}`;
      card.innerHTML = `
        <div class="review-card-top">
          <button type="button" class="review-card-link" title="Open ${escapeHtml(entry.short_name)} · ${escapeHtml(entry.title)}">
            <span class="checklist-q-slot">${escapeHtml(entry.short_name || entry.problem_id)}</span>
            <span>${escapeHtml(entry.title || entry.problem_id)}</span>
          </button>
          <div class="review-card-meta">
            <span>${escapeHtml(entry.contest_title || entry.contest_id)}</span>
            <span>&bull; Interval ${Number(entry.interval_days || 1)}d</span>
            <span>&bull; EF ${Number(entry.ease_factor || 2.5).toFixed(2)}</span>
            <span class="review-due-tag${dueMeta.isOverdue ? " is-overdue" : ""}">${escapeHtml(dueMeta.text)}</span>
          </div>
        </div>
        <div class="review-card-controls">
          <input type="text" class="review-note-input" placeholder="Recall note / key trick / mistake..." aria-label="Recall note for ${escapeHtml(entry.title || entry.problem_id)}" value="${escapeHtml(entry.note || "")}">
          <div class="review-actions-row">
            <button type="button" class="review-rate-pill rate-again" data-q="1">Again</button>
            <button type="button" class="review-rate-pill rate-hard" data-q="3">Hard</button>
            <button type="button" class="review-rate-pill rate-good" data-q="4">Good</button>
            <button type="button" class="review-rate-pill rate-easy" data-q="5">Easy</button>
            <button type="button" class="btn btn-xs btn-outline-subtle btn-review-remove" title="Remove from Review Queue">Remove</button>
          </div>
        </div>
      `;

      card.querySelector(".review-card-link").addEventListener("click", async () => {
        elements.contestChecklistModal.style.display = "none";
        await selectContest(entry.contest_id, entry.problem_id);
      });

      const noteInput = card.querySelector(".review-note-input");
      if (noteInput) {
        noteInput.addEventListener("change", () => {
          if (state.reviews && state.reviews[entry.key]) {
            state.reviews[entry.key].note = noteInput.value || "";
            scheduleUserStateSave(200);
          }
        });
      }

      card.querySelectorAll(".review-rate-pill[data-q]").forEach((btn) => {
        btn.addEventListener("click", () => {
          rateProblemForReview(entry.contest_id, entry.problem_id, Number(btn.dataset.q || 4));
        });
      });

      const removeBtn = card.querySelector(".btn-review-remove");
      if (removeBtn) {
        removeBtn.addEventListener("click", () => {
          if (state.reviews && state.reviews[entry.key]) {
            delete state.reviews[entry.key];
            updateReviewDueBadge();
            scheduleUserStateSave(150);
            renderContestChecklistModal();
          }
        });
      }

      wrap.appendChild(card);
    });
  };

  appendGroup("Due Now", dueList, true);
  appendGroup("Upcoming", upcomingList, false);
  grid.appendChild(wrap);
  refreshIcons();
}

function openContestChecklistModal() {
  if (!elements.contestChecklistModal) return;
  hydrateChecklistFromExistingProgress();
  updateReviewDueBadge();
  renderContestChecklistModal();
  elements.contestChecklistModal.style.display = "flex";
  refreshIcons();
}

function openChecklistModalTab(filterTab = "all") {
  state.checklistFilter = filterTab || "all";
  document.querySelectorAll(".checklist-filter-btn").forEach((b) => {
    const isAct = (b.dataset.checklistFilter || "all") === state.checklistFilter;
    b.classList.toggle("active", isAct);
    b.setAttribute("aria-selected", isAct ? "true" : "false");
  });
  if (state.checklistFilter === "analytics") {
    state.analyticsCache = null;
  }
  openContestChecklistModal();
}

function formatAnalyticsDuration(sec) {
  if (!Number.isFinite(Number(sec)) || Number(sec) <= 0) return "—";
  const total = Math.round(Number(sec));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  if (h > 0) return `${h}h ${m}m`;
  return `${m}m ${String(s).padStart(2, "0")}s`;
}

function renderAnalyticsVerticalBars(buckets, mode) {
  const safeBuckets = Array.isArray(buckets) ? buckets : [];
  const maxVal = Math.max(1, ...safeBuckets.map((b) => Number(b.total || 0)));
  return safeBuckets
    .map((b, idx) => {
      const total = Number(b.total || 0);
      const ac = Number(b.ac || 0);
      const totalPct = total > 0 ? Math.max(8, Math.round((total / maxVal) * 100)) : 0;
      const acPct = ac > 0 ? Math.max(8, Math.round((ac / maxVal) * 100)) : 0;
      const shortLabel = mode === "activity"
        ? (idx === 13 ? "Now" : (idx % 3 === 0 ? (b.label || "").split(" ")[1] || b.label : ""))
        : (idx === 0 ? "Due" : (idx % 2 === 1 ? b.label : ""));
      const ariaText = mode === "activity"
        ? `${b.date_iso || b.label}: ${total} submissions, ${ac} accepted`
        : `${b.label} (${b.date_iso}): ${total} review${total === 1 ? "" : "s"} due`;
      const fillHtml = mode === "activity"
        ? `<div class="analytics-bar-fill is-total" style="height:${totalPct}%;"></div>` +
          (ac > 0 ? `<div class="analytics-bar-fill is-ac" style="height:${acPct}%;"></div>` : "")
        : `<div class="analytics-bar-fill${idx === 0 && total > 0 ? " is-due" : ""}" style="height:${totalPct}%;"></div>`;
      return `
        <div class="analytics-bar-col" title="${escapeHtml(ariaText)}" aria-label="${escapeHtml(ariaText)}">
          <span class="analytics-bar-count">${total > 0 ? total : ""}</span>
          <div class="analytics-bar-track">${fillHtml}</div>
          <span class="analytics-bar-label">${escapeHtml(shortLabel)}</span>
        </div>
      `;
    })
    .join("");
}

function renderAnalyticsHorizontalRows(items, labelFn, metaFn, pctFn, toneFn) {
  if (!Array.isArray(items) || items.length === 0) {
    return `<div class="analytics-status-msg">No data recorded yet.</div>`;
  }
  return `
    <div class="analytics-hlist">
      ${items
        .map((item) => {
          const pct = Math.max(0, Math.min(100, Number(pctFn(item) || 0)));
          const tone = toneFn ? toneFn(item) : "";
          return `
            <div class="analytics-hrow">
              <span class="analytics-hrow-label" title="${escapeHtml(labelFn(item))}">${escapeHtml(labelFn(item))}</span>
              <div class="analytics-progress-mini-track">
                <div class="analytics-progress-mini-fill${tone ? " " + tone : ""}" style="width:${pct}%;"></div>
              </div>
              <span class="analytics-hrow-meta">${escapeHtml(metaFn(item))}</span>
            </div>
          `;
        })
        .join("")}
    </div>
  `;
}

function renderAnalyticsDashboardContent(data, query) {
  const grid = elements.contestChecklistGrid;
  if (!grid || !data || state.checklistFilter !== "analytics") return;

  const ov = data.overview || {};
  const verdicts = data.verdict_counts || {};
  const solvedPct = ov.total_problems > 0 ? Math.round((ov.solved_count / ov.total_problems) * 100) : 0;
  const verdictOrder = ["AC", "WA", "TLE", "MLE", "RE", "CE"];
  const verdictChips = verdictOrder
    .filter((v) => Number(verdicts[v] || 0) > 0)
    .map((v) => {
      const cls = v === "AC" ? " is-ac" : (v === "WA" || v === "RE" ? " is-wa" : (v === "TLE" || v === "CE" ? " is-tle" : ""));
      return `<span class="analytics-verdict-chip${cls}">${v}: ${Number(verdicts[v])}</span>`;
    })
    .join("");

  let topics = Array.isArray(data.topics) ? data.topics.slice() : [];
  if (query) {
    topics = topics.filter((t) => (t.tag || "").toLowerCase().includes(query) || (t.sample_label || "").toLowerCase().includes(query));
  }
  const sortKey = state.analyticsSort || "weakest";
  if (sortKey === "attempted") {
    topics.sort((a, b) => Number(b.attempts || 0) - Number(a.attempts || 0) || Number(b.total || 0) - Number(a.total || 0));
  } else if (sortKey === "solved") {
    topics.sort((a, b) => Number(b.solved || 0) - Number(a.solved || 0) || Number(b.total || 0) - Number(a.total || 0));
  } else {
    topics.sort((a, b) => Number(b.weakness_score || 0) - Number(a.weakness_score || 0) || Number(b.due_count || 0) - Number(a.due_count || 0));
  }

  const topicRowsHtml = topics.length > 0
    ? topics
        .map((t) => {
          const pct = t.total > 0 ? Math.round((t.solved / t.total) * 100) : 0;
          const accText = t.accuracy_pct !== null && t.accuracy_pct !== undefined ? `${Number(t.accuracy_pct).toFixed(0)}%` : "—";
          const accTone = t.accuracy_pct === null || t.accuracy_pct === undefined ? "" : (t.accuracy_pct < 50 ? "is-red" : (t.accuracy_pct < 80 ? "is-amber" : ""));
          const isWeak = (t.attempts > 0 && Number(t.accuracy_pct) < 60) || Number(t.due_count || 0) > 0 || (t.avg_ease_factor && Number(t.avg_ease_factor) < 2.2);
          const jumpBtn = t.sample_contest_id && t.sample_problem_id
            ? `<button type="button" class="analytics-topic-jump" data-jump-cid="${escapeHtml(t.sample_contest_id)}" data-jump-pid="${escapeHtml(t.sample_problem_id)}" title="Open ${escapeHtml(t.sample_label || t.sample_problem_id)}">Practice</button>`
            : "—";
          return `
            <tr>
              <td>
                <span class="analytics-tag-cell">
                  <span>${escapeHtml(t.tag)}</span>
                  ${isWeak ? `<span class="analytics-weak-pill">Focus</span>` : ""}
                </span>
              </td>
              <td>
                <div class="analytics-progress-mini">
                  <div class="analytics-progress-mini-track">
                    <div class="analytics-progress-mini-fill${accTone ? " " + accTone : ""}" style="width:${pct}%;"></div>
                  </div>
                  <span>${t.solved}/${t.total}</span>
                </div>
              </td>
              <td>${accText}${t.attempts > 0 ? ` <span style="color:var(--text-muted)">(${t.ac_attempts}/${t.attempts})</span>` : ""}</td>
              <td>${formatAnalyticsDuration(t.median_solve_sec)}</td>
              <td>${t.avg_ease_factor !== null && t.avg_ease_factor !== undefined ? Number(t.avg_ease_factor).toFixed(2) : "—"}</td>
              <td>${Number(t.due_count || 0) > 0 ? `<span class="review-due-pill">${t.due_count}</span>` : "0"}</td>
              <td>${jumpBtn}</td>
            </tr>
          `;
        })
        .join("")
    : `<tr><td colspan="7" style="text-align:center;color:var(--text-muted);padding:16px;">No matching topics found.</td></tr>`;

  const ratingsHtml = renderAnalyticsHorizontalRows(
    data.ratings || [],
    (r) => r.label,
    (r) => `${r.solved}/${r.total}${r.accuracy_pct !== null && r.accuracy_pct !== undefined ? ` · ${Number(r.accuracy_pct).toFixed(0)}%` : ""}`,
    (r) => (r.total > 0 ? (r.solved / r.total) * 100 : 0),
    (r) => (r.accuracy_pct !== null && r.accuracy_pct < 50 ? "is-red" : (r.accuracy_pct !== null && r.accuracy_pct < 80 ? "is-amber" : ""))
  );

  const langHtml = renderAnalyticsHorizontalRows(
    data.languages || [],
    (l) => (l.lang === "cpp" ? "C++" : (l.lang === "java" ? "Java" : "Python")),
    (l) => `${l.ac_attempts}/${l.attempts} (${Number(l.accuracy_pct).toFixed(0)}%)`,
    (l) => l.accuracy_pct,
    (l) => (l.accuracy_pct < 50 ? "is-red" : (l.accuracy_pct < 80 ? "is-amber" : ""))
  );

  const wrap = document.createElement("div");
  wrap.className = "analytics-dashboard";
  wrap.innerHTML = `
    <div class="analytics-kpi-grid">
      <div class="analytics-kpi-card">
        <span class="analytics-kpi-label">Solved Problems</span>
        <span class="analytics-kpi-value">${Number(ov.solved_count || 0)} / ${Number(ov.total_problems || 0)}</span>
        <span class="analytics-kpi-sub">${solvedPct}% completed overall</span>
      </div>
      <div class="analytics-kpi-card">
        <span class="analytics-kpi-label">Submit Accuracy</span>
        <span class="analytics-kpi-value">${Number(ov.total_attempts || 0) > 0 ? `${Number(ov.accuracy_pct || 0).toFixed(1)}%` : "—"}</span>
        <span class="analytics-kpi-sub">${Number(ov.ac_attempts || 0)} AC / ${Number(ov.total_attempts || 0)} attempts</span>
        ${verdictChips ? `<div class="analytics-verdict-strip">${verdictChips}</div>` : ""}
      </div>
      <div class="analytics-kpi-card">
        <span class="analytics-kpi-label">Median Solve Time</span>
        <span class="analytics-kpi-value">${formatAnalyticsDuration(ov.median_solve_sec)}</span>
        <span class="analytics-kpi-sub">Across timed solved problems</span>
      </div>
      <div class="analytics-kpi-card">
        <span class="analytics-kpi-label">SM-2 Queue Health</span>
        <span class="analytics-kpi-value">${Number(ov.due_now_count || 0)} Due</span>
        <span class="analytics-kpi-sub">${Number(ov.scheduled_reviews || 0)} scheduled &bull; Avg EF ${ov.avg_ease_factor !== null && ov.avg_ease_factor !== undefined ? Number(ov.avg_ease_factor).toFixed(2) : "—"}</span>
      </div>
    </div>

    <div class="analytics-charts-grid">
      <section class="analytics-panel" aria-label="14-day SM-2 review forecast">
        <div class="analytics-panel-head">
          <h3 class="analytics-panel-title">SM-2 Review Forecast (14 Days)</h3>
          <span class="analytics-panel-meta">Due today + upcoming load</span>
        </div>
        <div class="analytics-bar-chart" role="img" aria-label="14-day SM-2 review forecast chart">
          ${renderAnalyticsVerticalBars(data.review_forecast, "forecast")}
        </div>
      </section>
      <section class="analytics-panel" aria-label="14-day submission activity">
        <div class="analytics-panel-head">
          <h3 class="analytics-panel-title">Submission Activity (14 Days)</h3>
          <span class="analytics-panel-meta">Blue: total &bull; Green: AC</span>
        </div>
        <div class="analytics-bar-chart" role="img" aria-label="14-day submission activity chart">
          ${renderAnalyticsVerticalBars(data.activity_14d, "activity")}
        </div>
      </section>
    </div>

    <section class="analytics-panel" aria-label="Topic mastery and weakness breakdown">
      <div class="analytics-panel-head">
        <h3 class="analytics-panel-title">Topic Mastery &amp; Weaknesses</h3>
        <div class="analytics-topic-toolbar">
          <label for="analytics-sort-select" class="sr-only">Sort topics</label>
          <select id="analytics-sort-select" class="analytics-sort-select">
            <option value="weakest"${sortKey === "weakest" ? " selected" : ""}>Weakest First</option>
            <option value="attempted"${sortKey === "attempted" ? " selected" : ""}>Most Attempted</option>
            <option value="solved"${sortKey === "solved" ? " selected" : ""}>Most Solved</option>
          </select>
          <button type="button" id="btn-refresh-analytics" class="btn btn-xs btn-outline-subtle">Refresh</button>
        </div>
      </div>
      <div class="analytics-table-wrap">
        <table class="analytics-table">
          <thead>
            <tr>
              <th scope="col">Tag</th>
              <th scope="col">Solved</th>
              <th scope="col">Accuracy</th>
              <th scope="col">Median Time</th>
              <th scope="col">Avg EF</th>
              <th scope="col">Due</th>
              <th scope="col">Action</th>
            </tr>
          </thead>
          <tbody>${topicRowsHtml}</tbody>
        </table>
      </div>
    </section>

    <div class="analytics-split-grid">
      <section class="analytics-panel" aria-label="Difficulty rating breakdown">
        <div class="analytics-panel-head">
          <h3 class="analytics-panel-title">By Difficulty Rating</h3>
          <span class="analytics-panel-meta">Solved / Total &bull; Accuracy</span>
        </div>
        ${ratingsHtml}
      </section>
      <section class="analytics-panel" aria-label="Language breakdown">
        <div class="analytics-panel-head">
          <h3 class="analytics-panel-title">By Language</h3>
          <span class="analytics-panel-meta">AC / Attempts</span>
        </div>
        ${langHtml}
      </section>
    </div>
  `;

  grid.innerHTML = "";
  grid.appendChild(wrap);

  const sortSelect = wrap.querySelector("#analytics-sort-select");
  if (sortSelect) {
    sortSelect.addEventListener("change", (e) => {
      state.analyticsSort = e.target.value || "weakest";
      renderAnalyticsDashboardContent(data, (state.checklistSearch || "").trim().toLowerCase());
    });
  }
  const refreshBtn = wrap.querySelector("#btn-refresh-analytics");
  if (refreshBtn) {
    refreshBtn.addEventListener("click", () => {
      state.analyticsCache = null;
      renderAnalyticsModalView((state.checklistSearch || "").trim().toLowerCase(), true);
    });
  }
  wrap.querySelectorAll(".analytics-topic-jump").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const cid = btn.dataset.jumpCid;
      const pid = btn.dataset.jumpPid;
      if (!cid || !pid) return;
      elements.contestChecklistModal.style.display = "none";
      await selectContest(cid, pid);
    });
  });

  refreshIcons();
}

async function renderAnalyticsModalView(query, forceRefresh = false) {
  const grid = elements.contestChecklistGrid;
  if (!grid) return;

  if (!forceRefresh && state.analyticsCache && (Date.now() - Number(state.analyticsCache.fetchedAt || 0)) < 15000) {
    renderAnalyticsDashboardContent(state.analyticsCache.data, query);
    return;
  }

  grid.innerHTML = `<div class="analytics-dashboard"><div class="analytics-status-msg" role="status" aria-live="polite">Loading topic &amp; SM-2 analytics...</div></div>`;
  try {
    const res = await fetch("/api/analytics");
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    state.analyticsCache = { data, fetchedAt: Date.now() };
    if (state.checklistFilter === "analytics") {
      renderAnalyticsDashboardContent(data, (state.checklistSearch || "").trim().toLowerCase());
    }
  } catch (err) {
    if (state.checklistFilter === "analytics") {
      grid.innerHTML = `<div class="analytics-dashboard"><div class="analytics-status-msg" role="status" aria-live="polite">Failed to load analytics. Click Refresh or reopen the tab.</div></div>`;
    }
  }
}

function renderContestChecklistModal() {
  if (!elements.contestChecklistGrid) return;
  updateReviewDueBadge();
  const contests = Array.isArray(state.contests) ? state.contests : [];
  const mainContests = contests.filter((c) => c.contest_id !== "mock-quiz" && !c.is_practice);
  const practiceSheets = contests.filter((c) => c.is_practice);

  let completedContests = 0;
  let totalMainProblems = 0;
  let checkedMainProblems = 0;

  mainContests.forEach((c) => {
    const st = getContestChecklistStats(c);
    totalMainProblems += st.total;
    checkedMainProblems += st.checked;
    if (st.isCompleted) completedContests++;
  });

  let checkedPracticeProblems = 0;
  let totalPracticeProblems = 0;
  practiceSheets.forEach((c) => {
    const st = getContestChecklistStats(c);
    totalPracticeProblems += st.total;
    checkedPracticeProblems += st.checked;
  });

  if (elements.checklistContestsSummary) {
    elements.checklistContestsSummary.textContent = `${completedContests} / ${mainContests.length} Contests Completed`;
  }
  if (elements.checklistProblemsSummary) {
    elements.checklistProblemsSummary.textContent = practiceSheets.length > 0
      ? `${checkedMainProblems} / ${totalMainProblems} Contest Questions Checked • ${checkedPracticeProblems} / ${totalPracticeProblems} Practice Sheet Problems`
      : `${checkedMainProblems} / ${totalMainProblems} Contest Questions Checked`;
  }
  if (elements.checklistOverallFill) {
    const pct = totalMainProblems > 0 ? Math.round((checkedMainProblems / totalMainProblems) * 100) : 0;
    elements.checklistOverallFill.style.width = `${pct}%`;
  }

  const filterMode = state.checklistFilter || "all";
  const query = (state.checklistSearch || "").trim().toLowerCase();

  elements.contestChecklistGrid.innerHTML = "";
  if (filterMode === "reviews") {
    renderReviewQueueModalView(query);
    return;
  }
  if (filterMode === "analytics") {
    renderAnalyticsModalView(query);
    return;
  }
  contests.forEach((contest) => {
    if (filterMode === "contests" && contest.is_practice) return;
    if (filterMode === "practice" && !contest.is_practice) return;

    const allProblems = contest.problems || [];
    const matchingProblems = query
      ? allProblems.filter((p) => {
          const sheetHit = (contest.title || "").toLowerCase().includes(query);
          const pHit = (p.short_name || "").toLowerCase().includes(query) || (p.name || "").toLowerCase().includes(query);
          return sheetHit || pHit;
        })
      : allProblems;

    if (query && matchingProblems.length === 0) return;

    const stats = getContestChecklistStats(contest);
    const statuses = getStoredStatusesForContest(contest.contest_id);
    const isActiveContest = contest.contest_id === state.activeContestId;

    const card = document.createElement("div");
    card.className = `checklist-contest-card${stats.isCompleted ? " is-completed" : ""}${isActiveContest ? " is-active-contest" : ""}`;
    const pct = stats.total > 0 ? Math.round((stats.checked / stats.total) * 100) : 0;
    const pillLabel = stats.isCompleted ? `Completed ${stats.checked}/${stats.total}` : `${stats.checked}/${stats.total}`;
    const largeSheetClass = matchingProblems.length > 8 ? " is-large-sheet" : "";

    card.innerHTML = `
      <div class="checklist-card-header">
        <div class="checklist-card-title-wrap">
          <i data-lucide="${stats.isCompleted ? "check-circle-2" : "circle"}" class="checklist-card-check-icon"></i>
          <button type="button" class="checklist-card-title" title="Open ${escapeHtml(contest.title)}">${escapeHtml(contest.title)}</button>
        </div>
        <span class="checklist-card-pill">${escapeHtml(pillLabel)}</span>
      </div>
      <div class="checklist-card-bar">
        <div class="checklist-card-bar-fill" style="width: ${pct}%;"></div>
      </div>
      <div class="checklist-q-list checklist-questions-list${largeSheetClass}"></div>
    `;

    card.querySelector(".checklist-card-title").addEventListener("click", async () => {
      elements.contestChecklistModal.style.display = "none";
      if (contest.contest_id !== state.activeContestId) {
        await selectContest(contest.contest_id);
      }
    });

    const qListEl = card.querySelector(".checklist-q-list");
    matchingProblems.forEach((prob) => {
      const checked = isProblemCheckedInChecklist(contest.contest_id, prob.problem_id);
      const stat = statuses[prob.problem_id];
      let statusChip = `<span class="checklist-q-status status-todo">Todo</span>`;
      if (checked && stat && stat.verdict === "AC") {
        statusChip = `<span class="checklist-q-status status-ac">AC</span>`;
      } else if (checked) {
        statusChip = `<span class="checklist-q-status status-done">Checked</span>`;
      } else if (stat && stat.verdict) {
        statusChip = `<span class="checklist-q-status status-fail">${escapeHtml(stat.verdict)}</span>`;
      }

      const row = document.createElement("div");
      row.className = `checklist-q-row${checked ? " is-checked" : ""}`;
      row.innerHTML = `
        <div class="checklist-q-left">
          <button type="button" class="checklist-box-btn" aria-pressed="${checked ? "true" : "false"}" title="${checked ? "Uncheck problem" : "Mark problem completed"}">
            <i data-lucide="check"></i>
          </button>
          <button type="button" class="checklist-q-link" title="Open ${escapeHtml(prob.short_name)} · ${escapeHtml(prob.name)}">
            <span class="checklist-q-slot">${escapeHtml(prob.short_name)}</span>
            <span class="checklist-q-title">${escapeHtml(prob.name)}</span>
          </button>
        </div>
        ${statusChip}
      `;

      row.querySelector(".checklist-box-btn").addEventListener("click", () => {
        setProblemChecklistState(contest.contest_id, prob.problem_id, !checked, "manual");
        renderContestChecklistModal();
      });

      row.querySelector(".checklist-q-link").addEventListener("click", async () => {
        elements.contestChecklistModal.style.display = "none";
        await selectContest(contest.contest_id, prob.problem_id);
      });

      qListEl.appendChild(row);
    });

    elements.contestChecklistGrid.appendChild(card);
  });

  if (elements.contestChecklistGrid.children.length === 0) {
    const emptyBox = document.createElement("div");
    emptyBox.className = "custom-tests-empty";
    if (filterMode === "practice" && practiceSheets.length === 0 && !query) {
      emptyBox.innerHTML = `
        <div style="margin-bottom: 10px;">No local CP practice folders linked yet.</div>
        <button type="button" id="btn-checklist-link-practice" class="btn btn-outline-subtle">Link a Practice Folder</button>
      `;
      const linkBtn = emptyBox.querySelector("#btn-checklist-link-practice");
      if (linkBtn) {
        linkBtn.addEventListener("click", () => {
          elements.contestChecklistModal.style.display = "none";
          openPracticeFoldersModal();
        });
      }
    } else {
      emptyBox.textContent = "No matching contests or practice sheets.";
    }
    elements.contestChecklistGrid.appendChild(emptyBox);
  }

  refreshIcons();
}

// =====================================================================
// VS Code-Style Left Sidebar Toggle
// =====================================================================

function toggleSidebar(forceOpen = null) {
  const isCurrentlyCollapsed = elements.panePdf.classList.contains("collapsed");
  const shouldOpen = forceOpen !== null ? forceOpen : isCurrentlyCollapsed;

  if (shouldOpen) {
    elements.panePdf.classList.remove("collapsed");
    if (elements.resizerCols) elements.resizerCols.classList.remove("hidden");
    if (elements.btnToggleSidebar) {
      elements.btnToggleSidebar.classList.add("active");
      elements.btnToggleSidebar.style.display = "none";
    }
    state.isSidebarOpen = true;
  } else {
    elements.panePdf.classList.add("collapsed");
    if (elements.resizerCols) elements.resizerCols.classList.add("hidden");
    if (elements.btnToggleSidebar) {
      elements.btnToggleSidebar.classList.remove("active");
      elements.btnToggleSidebar.style.display = "inline-flex";
    }
    state.isSidebarOpen = false;
  }
  refreshIcons();
  if (state.monacoEditor) {
    setTimeout(() => state.monacoEditor.layout(), 60);
  }
}

// =====================================================================
// LeetCode-Style Left Pane Tabs (Description | Submissions & Output History)
// =====================================================================

function getSubmissionStorageKey() {
  return `localcp_sub_history_${getActiveScopeKey()}`;
}

function loadSubmissionHistoryMap() {
  try {
    const raw = localStorage.getItem(getSubmissionStorageKey());
    const parsed = raw ? JSON.parse(raw) : {};
    let changed = false;
    Object.keys(parsed).forEach((k) => {
      if (Array.isArray(parsed[k])) {
        const filtered = parsed[k].filter((entry) => entry && entry.suite !== "sample");
        if (filtered.length !== parsed[k].length) {
          changed = true;
          if (filtered.length > 0) {
            parsed[k] = filtered;
          } else {
            delete parsed[k];
          }
        }
      }
    });
    state.submissionHistoryMap = parsed;
    if (changed) {
      saveSubmissionHistoryMap();
    }
  } catch (e) {
    state.submissionHistoryMap = {};
  }
}

function saveSubmissionHistoryMap() {
  const key = getSubmissionStorageKey();
  try {
    localStorage.setItem(key, JSON.stringify(state.submissionHistoryMap));
  } catch (e) {
    // Trim code snapshots from older entries if localStorage quota is exceeded
    try {
      Object.values(state.submissionHistoryMap).forEach((list) => {
        if (Array.isArray(list)) {
          list.slice(3).forEach((item) => {
            item.code = "";
          });
        }
      });
      localStorage.setItem(key, JSON.stringify(state.submissionHistoryMap));
    } catch (_) {}
  }
}

function getProblemHistoryKey(contestId = state.activeContestId, problemId = state.activeProblemId) {
  if (!contestId || !problemId) return null;
  return `${contestId}/${problemId}`;
}

function getProblemHistory(contestId = state.activeContestId, problemId = state.activeProblemId) {
  const k = getProblemHistoryKey(contestId, problemId);
  if (!k) return [];
  const list = state.submissionHistoryMap[k];
  return Array.isArray(list) ? list.filter((entry) => entry && entry.suite !== "sample") : [];
}

function updateLeftSubmissionsBadge() {
  if (!elements.leftSubCount) return;
  const count = getProblemHistory().length;
  elements.leftSubCount.textContent = String(count);
  elements.leftSubCount.style.display = count > 0 ? "inline-flex" : "none";
}

function formatRunClock(ts) {
  try {
    const d = new Date(ts);
    return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  } catch (e) {
    return "";
  }
}

function verdictFullName(verdict) {
  const v = (verdict || "").toUpperCase();
  if (v === "AC") return "Accepted";
  if (v === "WA") return "Wrong Answer";
  if (v === "TLE") return "Time Limit Exceeded";
  if (v === "MLE") return "Memory Limit Exceeded";
  if (v === "RE") return "Runtime Error";
  if (v === "CE") return "Compile Error";
  return v || "Unknown";
}

function updateDescriptionOriginHeader(problem = state.activeProblem) {
  if (!elements.descriptionOriginHeader || !elements.originContestLabel) return;
  if (problem && problem.source_contest_id) {
    const contestTitle = problem.source_contest_title || problem.source_contest_id;
    const shortName = problem.short_name || "";
    const probTitle = problem.name || problem.source_problem_id || "";
    elements.originContestLabel.innerHTML =
      `Belongs to <strong>${escapeHtml(contestTitle)}</strong> &bull; Problem ${escapeHtml(shortName)}` +
      (probTitle ? ` — ${escapeHtml(probTitle)}` : "");
    elements.originContestLabel.title = `${contestTitle} / ${problem.source_problem_id || probTitle}`;
    elements.descriptionOriginHeader.style.display = "flex";
    refreshIcons();
  } else {
    elements.descriptionOriginHeader.style.display = "none";
  }
}

let _solutionColorizeSeq = 0;

function getCurrentOfficialSolutionItem(payload) {
  if (!payload) return null;
  const lang = normalizeSupportedLang(state.solutionViewLang);
  const items = Array.isArray(payload[lang]) ? payload[lang] : [];
  if (items.length === 0) return null;
  const idx = Number(state.solutionSelectedVariant[lang] || 0);
  return items[idx] || items[0];
}

function renderOfficialSolutionPanel(payload) {
  if (!elements.solutionEmptyState || !elements.solutionContentWrap) return;
  if (state.timer.mode === "contest") {
    elements.solutionEmptyState.style.display = "flex";
    elements.solutionContentWrap.style.display = "none";
    if (elements.solutionEmptyMsg) {
      elements.solutionEmptyMsg.textContent = "Official solutions are hidden during Contest mode. Switch to Practice mode to view.";
    }
    return;
  }

  const pyList = (payload && Array.isArray(payload.python)) ? payload.python : [];
  const javaList = (payload && Array.isArray(payload.java)) ? payload.java : [];
  const cppList = (payload && Array.isArray(payload.cpp)) ? payload.cpp : [];
  const listsByLang = { python: pyList, java: javaList, cpp: cppList };

  if (pyList.length === 0 && javaList.length === 0 && cppList.length === 0) {
    elements.solutionEmptyState.style.display = "flex";
    elements.solutionContentWrap.style.display = "none";
    if (elements.solutionEmptyMsg) {
      elements.solutionEmptyMsg.textContent = "No official or source solution available for this problem.";
    }
    refreshIcons();
    return;
  }

  let lang = normalizeSupportedLang(state.solutionViewLang);
  if (listsByLang[lang].length === 0) {
    lang = ["python", "cpp", "java"].find((k) => listsByLang[k].length > 0) || "python";
  }
  state.solutionViewLang = lang;

  const btnMap = {
    python: elements.btnSolLangPython,
    java: elements.btnSolLangJava,
    cpp: elements.btnSolLangCpp,
  };
  Object.entries(btnMap).forEach(([k, btn]) => {
    if (!btn) return;
    btn.classList.toggle("active", lang === k);
    btn.disabled = listsByLang[k].length === 0;
  });

  const items = listsByLang[lang];
  let selIdx = Number(state.solutionSelectedVariant[lang] || 0);
  if (selIdx < 0 || selIdx >= items.length) selIdx = 0;
  state.solutionSelectedVariant[lang] = selIdx;
  const activeItem = items[selIdx];

  if (elements.solVariantSelect) {
    elements.solVariantSelect.innerHTML = "";
    items.forEach((item, i) => {
      const opt = document.createElement("option");
      opt.value = String(i);
      opt.textContent = item.is_primary ? `${item.filename} (Recommended)` : item.filename;
      elements.solVariantSelect.appendChild(opt);
    });
    elements.solVariantSelect.value = String(selIdx);
    elements.solVariantSelect.style.display = items.length > 1 ? "inline-block" : "none";
  }

  elements.solutionEmptyState.style.display = "none";
  elements.solutionContentWrap.style.display = "flex";

  if (elements.solutionFileMeta) {
    elements.solutionFileMeta.textContent = (state.activeProblem && state.activeProblem.is_practice)
      ? `original/${activeItem.filename}`
      : `submissions/${activeItem.ref_path}`;
  }

  const codeText = activeItem.code || "";
  if (elements.solutionCodePre) {
    elements.solutionCodePre.textContent = codeText;
    if (window.monaco && window.monaco.editor && typeof window.monaco.editor.colorize === "function") {
      const seq = ++_solutionColorizeSeq;
      const monacoLang = toMonacoLang(lang);
      window.monaco.editor.colorize(codeText, monacoLang, { tabSize: 4 }).then((coloredHtml) => {
        if (seq !== _solutionColorizeSeq || !elements.solutionCodePre) return;
        elements.solutionCodePre.innerHTML = coloredHtml;
      }).catch(() => {});
    }
  }
  refreshIcons();
}

async function loadAndRenderOfficialSolution() {
  if (!state.activeContestId || !state.activeProblemId || state.timer.mode === "contest") return;
  const cacheKey = `${state.activeContestId}/${state.activeProblemId}`;
  if (state.solutionsCache[cacheKey]) {
    renderOfficialSolutionPanel(state.solutionsCache[cacheKey]);
    return;
  }

  if (elements.solutionContentWrap) elements.solutionContentWrap.style.display = "none";
  if (elements.solutionEmptyState) elements.solutionEmptyState.style.display = "flex";
  if (elements.solutionEmptyMsg) elements.solutionEmptyMsg.textContent = "Loading solutions...";

  try {
    const res = await fetch(`/api/problems/${state.activeContestId}/${state.activeProblemId}/solutions`);
    if (!res.ok) throw new Error("Failed to fetch official solutions");
    const data = await res.json();
    state.solutionsCache[cacheKey] = data;
    if (`${state.activeContestId}/${state.activeProblemId}` === cacheKey && state.leftTab === "solution") {
      renderOfficialSolutionPanel(data);
    }
  } catch (err) {
    if (elements.solutionEmptyState) elements.solutionEmptyState.style.display = "flex";
    if (elements.solutionEmptyMsg) elements.solutionEmptyMsg.textContent = "Could not load solutions for this problem.";
  }
}

function setLeftTab(tabName) {
  let target = "description";
  if (tabName === "submissions") target = "submissions";
  else if (tabName === "solution" && state.timer.mode !== "contest") target = "solution";
  state.leftTab = target;
  if (elements.leftPaneTabs) {
    elements.leftPaneTabs.querySelectorAll(".left-tab").forEach((btn) => {
      const isSelected = btn.dataset.leftTab === target;
      btn.classList.toggle("active", isSelected);
      btn.setAttribute("aria-selected", isSelected ? "true" : "false");
    });
  }
  if (elements.leftViewDescription) {
    elements.leftViewDescription.classList.toggle("active", target === "description");
  }
  if (elements.leftViewSubmissions) {
    elements.leftViewSubmissions.classList.toggle("active", target === "submissions");
  }
  if (elements.leftViewSolution) {
    elements.leftViewSolution.classList.toggle("active", target === "solution");
  }
  if (target === "submissions") {
    renderSubmissionsHistory();
  } else if (target === "solution") {
    loadAndRenderOfficialSolution();
  }
}

function openFullOutputModal(title, text) {
  if (!elements.fullOutputModal) return;
  if (elements.fullOutputTitle) {
    elements.fullOutputTitle.textContent = title || "Full Output";
  }
  if (elements.fullOutputText) {
    elements.fullOutputText.textContent = text || "(empty)";
  }
  elements.fullOutputModal.style.display = "flex";
  refreshIcons();
}

function openLeftSubmissions(entryId = null) {
  if (window.innerWidth <= 1024) {
    setMobilePane("statement");
  } else if (!state.isSidebarOpen) {
    toggleSidebar(true);
  }
  if (entryId) {
    state.activeSubmissionId = entryId;
  }
  setLeftTab("submissions");
}

function formatSubLangLabel(lang) {
  if (lang === "cpp") return "C++ 20";
  if (lang === "java") return "Java";
  return "Python";
}

function getSavedAcceptedMap(contestId = state.activeContestId, problemId = state.activeProblemId) {
  const pKey = getProblemHistoryKey(contestId, problemId);
  if (!pKey) return { codeMap: {}, metaMap: {} };

  const serverCode = (state.acceptedCodeMap && state.acceptedCodeMap[pKey]) || {};
  const serverMeta = (state.acceptedMetaMap && state.acceptedMetaMap[pKey]) || {};
  const mergedCode = { ...serverCode };
  const mergedMeta = { ...serverMeta };

  // Fallback to local submission log AC entries if server snapshot hasn't hydrated yet
  const history = getProblemHistory(contestId, problemId);
  history.forEach((entry) => {
    if (entry && entry.verdict === "AC" && entry.suite === "all" && !entry.isReference && entry.code) {
      const l = entry.lang || "python";
      if (!mergedCode[l]) {
        mergedCode[l] = entry.code;
        mergedMeta[l] = {
          timestamp: entry.timestamp,
          maxTimeMs: entry.maxTimeMs,
          maxMemoryMb: entry.maxMemoryMb,
          passed: entry.passed,
          total: entry.total,
        };
      }
    }
  });

  return { codeMap: mergedCode, metaMap: mergedMeta };
}

async function restoreAcceptedCodeSnapshot(lang, code) {
  if (!code) return;
  const label = formatSubLangLabel(lang);
  const current = getEditorCode();
  if (current.trim() && current.trim() !== code.trim()) {
    if (!confirm(`Restore saved Accepted ${label} solution into your workspace? This replaces your current ${label} editor buffer.`)) {
      return;
    }
  }
  if (lang && lang !== state.activeLang) {
    if (elements.langSelect) elements.langSelect.value = lang;
    state.activeLang = lang;
  }
  state.activeRefPath = null;
  if (elements.refSubmissionSelect) elements.refSubmissionSelect.value = "";
  await loadActiveCode(true);
  setEditorCode(code, state.activeLang);
  await saveCodeToDisk();
}

function renderSavedAcceptedBar() {
  if (!elements.subAcceptedBar || !elements.subAcceptedPills) return;
  const { codeMap, metaMap } = getSavedAcceptedMap();
  const langs = ["cpp", "python", "java"].filter((l) => Boolean(codeMap[l] && codeMap[l].trim()));

  if (langs.length === 0) {
    elements.subAcceptedBar.style.display = "none";
    elements.subAcceptedPills.innerHTML = "";
    return;
  }

  elements.subAcceptedBar.style.display = "flex";
  elements.subAcceptedPills.innerHTML = "";
  langs.forEach((lang) => {
    const meta = metaMap[lang] || {};
    const timeText = typeof meta.maxTimeMs === "number" ? ` · ${meta.maxTimeMs.toFixed(0)} ms` : "";
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "sub-accepted-pill";
    btn.title = `Restore saved Accepted ${formatSubLangLabel(lang)} code to editor`;
    btn.innerHTML = `
      <i data-lucide="corner-up-left"></i>
      <span>Restore AC · ${escapeHtml(formatSubLangLabel(lang))}${escapeHtml(timeText)}</span>
    `;
    btn.addEventListener("click", () => restoreAcceptedCodeSnapshot(lang, codeMap[lang]));
    elements.subAcceptedPills.appendChild(btn);
  });
}

async function loadProblemHistoryFromServer(contestId = state.activeContestId, problemId = state.activeProblemId) {
  if (!contestId || !problemId) return;
  const pKey = getProblemHistoryKey(contestId, problemId);
  try {
    const res = await fetch(`/api/problems/${contestId}/${problemId}/history`);
    if (!res.ok) return;
    const data = await res.json();
    const serverEntries = Array.isArray(data.entries) ? data.entries : [];
    const localOnly = (state.submissionHistoryMap[pKey] || []).filter(
      (item) => item && item.suite === "custom_stdin" && !serverEntries.some((se) => se.id === item.id)
    );
    const merged = [...serverEntries, ...localOnly]
      .sort((a, b) => Number(b.timestamp || 0) - Number(a.timestamp || 0))
      .slice(0, 25);

    if (merged.length > 0) {
      state.submissionHistoryMap[pKey] = merged;
    } else if (!localOnly.length && state.submissionHistoryMap[pKey]) {
      // Keep local entries only if server had none yet (offline migration fallback)
    }

    state.acceptedCodeMap[pKey] = data.accepted_code && typeof data.accepted_code === "object" ? data.accepted_code : {};
    state.acceptedMetaMap[pKey] = data.accepted_meta && typeof data.accepted_meta === "object" ? data.accepted_meta : {};
    saveSubmissionHistoryMap();

    // Hydrate solved status badge if persisted AC submission exists on disk
    const hasAc = Object.keys(state.acceptedCodeMap[pKey]).length > 0 || merged.some((e) => e && e.verdict === "AC" && e.suite === "all");
    if (hasAc && !state.problemStatuses[problemId]) {
      state.problemStatuses[problemId] = { verdict: "AC", passed: 1, total: 1 };
      saveProblemStatusesMap();
      if (typeof renderProblemSelectorOptions === "function") {
        renderProblemSelectorOptions();
      }
    }

    if (contestId === state.activeContestId && problemId === state.activeProblemId) {
      updateLeftSubmissionsBadge();
      if (state.leftTab === "submissions") {
        renderSubmissionsHistory();
      } else {
        renderSavedAcceptedBar();
        refreshIcons();
      }
    }
  } catch (e) {}
}

function recordRunHistory({
  contestId = state.activeContestId,
  problemId = state.activeProblemId,
  kind = "Run",
  suite = "sample",
  lang = state.activeLang,
  verdict = "WA",
  passed = 0,
  total = 0,
  maxTimeMs = 0,
  maxMemoryMb = 0,
  compileError = "",
  results = [],
  customRun = null,
  code = "",
  isReference = false,
}) {
  // Sample test case runs belong in Test Verdicts only, never in the Submissions tab
  if (suite === "sample") return null;

  const pKey = getProblemHistoryKey(contestId, problemId);
  if (!pKey) return null;

  const entry = {
    id: `run_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
    timestamp: Date.now(),
    kind,
    suite,
    lang,
    verdict,
    passed,
    total,
    maxTimeMs: Number(maxTimeMs || 0),
    maxMemoryMb: Number(maxMemoryMb || 0),
    compileError: compileError || "",
    results: Array.isArray(results) ? results : [],
    customRun: customRun || null,
    code: code || "",
    isReference: Boolean(isReference),
  };

  const prev = Array.isArray(state.submissionHistoryMap[pKey]) ? state.submissionHistoryMap[pKey] : [];
  state.submissionHistoryMap[pKey] = [entry, ...prev].slice(0, 25);
  state.activeSubmissionId = entry.id;
  saveSubmissionHistoryMap();

  if (verdict === "AC" && suite === "all" && !isReference && code && code.trim()) {
    if (!state.acceptedCodeMap[pKey]) state.acceptedCodeMap[pKey] = {};
    if (!state.acceptedMetaMap[pKey]) state.acceptedMetaMap[pKey] = {};
    state.acceptedCodeMap[pKey][lang] = code;
    state.acceptedMetaMap[pKey][lang] = {
      timestamp: entry.timestamp,
      maxTimeMs: entry.maxTimeMs,
      maxMemoryMb: entry.maxMemoryMb,
      passed,
      total,
    };
  }

  if (contestId === state.activeContestId && problemId === state.activeProblemId) {
    updateLeftSubmissionsBadge();
    if (state.leftTab === "submissions") {
      renderSubmissionsHistory();
    } else {
      renderSavedAcceptedBar();
    }
  }
  return entry;
}

function renderSubmissionsHistory() {
  const history = getProblemHistory();
  updateLeftSubmissionsBadge();
  renderSavedAcceptedBar();

  if (history.length === 0) {
    if (elements.subEmptyState) elements.subEmptyState.style.display = "flex";
    if (elements.subContentWrap) elements.subContentWrap.style.display = "none";
    refreshIcons();
    return;
  }

  if (elements.subEmptyState) elements.subEmptyState.style.display = "none";
  if (elements.subContentWrap) elements.subContentWrap.style.display = "flex";

  if (!state.activeSubmissionId || !history.some((e) => e.id === state.activeSubmissionId)) {
    state.activeSubmissionId = history[0].id;
  }

  if (elements.subHistoryList) {
    elements.subHistoryList.innerHTML = "";
    history.forEach((entry) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `sub-history-item ${entry.id === state.activeSubmissionId ? "active" : ""}`;
      const langLabel = formatSubLangLabel(entry.lang);
      const countText = entry.suite === "custom_stdin"
        ? "Stdin"
        : (entry.verdict === "CE" ? "CE" : `${entry.passed}/${entry.total}`);
      btn.innerHTML = `
        <div class="sub-hist-left">
          <span class="verdict-badge ${getVerdictClass(entry.verdict)}">${escapeHtml(entry.verdict)}</span>
          <span class="sub-hist-kind">${escapeHtml(entry.kind)}</span>
          <span class="sub-hist-lang">${escapeHtml(langLabel)}</span>
        </div>
        <div class="sub-hist-right">
          <span>${escapeHtml(countText)}</span>
          <span>${entry.maxTimeMs.toFixed(0)} ms</span>
          <span>${escapeHtml(formatRunClock(entry.timestamp))}</span>
        </div>
      `;
      btn.addEventListener("click", () => {
        state.activeSubmissionId = entry.id;
        renderSubmissionsHistory();
      });
      elements.subHistoryList.appendChild(btn);
    });
  }

  const activeEntry = history.find((e) => e.id === state.activeSubmissionId) || history[0];
  selectSubmissionEntry(activeEntry);
}

function selectSubmissionEntry(entry) {
  if (!entry || !elements.subDetailView) return;
  state.activeSubmissionEntry = entry;
  elements.subDetailView.style.display = "flex";

  const verdictName = verdictFullName(entry.verdict);
  const langLabel = formatSubLangLabel(entry.lang);

  if (elements.subDetailBanner) {
    elements.subDetailBanner.style.display = "none";
  }

  if (elements.subDetailVerdict) {
    elements.subDetailVerdict.textContent = verdictName;
    elements.subDetailVerdict.className = `lc-verdict-title ${getVerdictClass(entry.verdict)}`;
  }

  if (elements.subDetailCounter) {
    const metaSuffix = ` · ${langLabel} · ${formatRunClock(entry.timestamp)}`;
    if (entry.suite === "custom_stdin") {
      elements.subDetailCounter.textContent = `Custom Input${metaSuffix}`;
    } else if (entry.verdict === "CE") {
      elements.subDetailCounter.textContent = `Build failed${metaSuffix}`;
    } else {
      elements.subDetailCounter.textContent = `${entry.passed} / ${entry.total} testcases passed${metaSuffix}`;
    }
  }

  if (elements.subDetailMetrics) {
    elements.subDetailMetrics.style.display = entry.verdict === "CE" ? "none" : "flex";
    if (elements.subDetailRuntime) elements.subDetailRuntime.textContent = `${entry.maxTimeMs.toFixed(1)} ms`;
    if (elements.subDetailMemory) elements.subDetailMemory.textContent = `${entry.maxMemoryMb.toFixed(1)} MB`;
  }

  // Compile error view
  if (entry.compileError) {
    if (elements.subDetailCeBox) elements.subDetailCeBox.style.display = "flex";
    if (elements.subDetailCeText) elements.subDetailCeText.textContent = entry.compileError;
    if (elements.subDetailInspector) elements.subDetailInspector.style.display = "none";
  } else if (entry.customRun) {
    if (elements.subDetailCeBox) elements.subDetailCeBox.style.display = "none";
    if (elements.subDetailInspector) elements.subDetailInspector.style.display = "flex";
    if (elements.subDetailPillsRow) elements.subDetailPillsRow.style.display = "none";
    if (elements.subDetailAllWrapper) elements.subDetailAllWrapper.style.display = "none";
    if (elements.subDetailExpectedGroup) elements.subDetailExpectedGroup.style.display = "none";
    if (elements.subDetailDiffGroup) elements.subDetailDiffGroup.style.display = "none";

    if (elements.subDetailStderrGroup && elements.subDetailStderrText) {
      if (entry.customRun.stderr) {
        elements.subDetailStderrGroup.style.display = "flex";
        elements.subDetailStderrText.textContent = entry.customRun.stderr;
      } else {
        elements.subDetailStderrGroup.style.display = "none";
      }
    }
    if (elements.subDetailInputText) elements.subDetailInputText.textContent = entry.customRun.input || "(empty stdin)";
    if (elements.subDetailOutputLabel) elements.subDetailOutputLabel.textContent = `Standard Output (${entry.customRun.verdict})`;
    if (elements.subDetailOutputText) elements.subDetailOutputText.textContent = entry.customRun.stdout || "(empty stdout)";
  } else {
    if (elements.subDetailCeBox) elements.subDetailCeBox.style.display = "none";
    const results = entry.results || [];
    if (elements.subDetailInspector) {
      elements.subDetailInspector.style.display = results.length > 0 ? "flex" : "none";
    }
    const failed = results.filter((t) => t.verdict !== "AC");
    const displayCases = failed.length > 0 ? failed : results;

    if (elements.subDetailPillsRow) {
      elements.subDetailPillsRow.style.display = displayCases.length > 0 ? "flex" : "none";
    }
    if (elements.subDetailPillsLabel) {
      elements.subDetailPillsLabel.textContent = failed.length > 0 ? "Failed Testcases:" : "Executed Testcases:";
    }
    if (elements.subDetailPills) {
      elements.subDetailPills.innerHTML = "";
      displayCases.forEach((tc, idx) => {
        const pill = document.createElement("button");
        pill.type = "button";
        const isFail = tc.verdict !== "AC";
        pill.className = `lc-case-pill ${isFail ? "failed" : "passed"} ${idx === 0 ? "active" : ""}`;
        pill.textContent = isFail ? `${tc.test_name} (${tc.verdict})` : tc.test_name;
        pill.addEventListener("click", () => {
          elements.subDetailPills.querySelectorAll(".lc-case-pill").forEach((p) => p.classList.remove("active"));
          pill.classList.add("active");
          selectSubmissionTestcase(tc);
        });
        elements.subDetailPills.appendChild(pill);
      });
    }

    if (elements.subDetailAllWrapper && elements.subDetailAllList) {
      elements.subDetailAllWrapper.style.display = results.length > 1 ? "block" : "none";
      elements.subDetailAllList.innerHTML = "";
      results.forEach((tc) => {
        const row = document.createElement("div");
        row.className = "lc-test-row";
        row.innerHTML = `
          <div class="lc-test-row-left">
            <span class="verdict-badge ${getVerdictClass(tc.verdict)}">${escapeHtml(tc.verdict)}</span>
            <span>${escapeHtml(tc.test_name)}</span>
          </div>
          <div class="lc-test-row-right">
            <span>${Number(tc.time_ms || 0).toFixed(1)} ms</span>
            <span>${Number(tc.memory_mb || 0).toFixed(1)} MB</span>
          </div>
        `;
        row.addEventListener("click", () => {
          elements.subDetailAllList.querySelectorAll(".lc-test-row").forEach((r) => r.classList.remove("active"));
          row.classList.add("active");
          selectSubmissionTestcase(tc);
        });
        elements.subDetailAllList.appendChild(row);
      });
    }

    if (displayCases.length > 0) {
      selectSubmissionTestcase(displayCases[0]);
    }
  }

  // Submitted code snapshot
  if (elements.subDetailCodeGroup && elements.subDetailCodeText) {
    if (entry.code) {
      elements.subDetailCodeGroup.style.display = "flex";
      elements.subDetailCodeLabel.textContent = `Submitted Code (${langLabel})`;
      elements.subDetailCodeText.textContent = entry.code;
    } else {
      elements.subDetailCodeGroup.style.display = "none";
    }
  }

  refreshIcons();
}

function selectSubmissionTestcase(tc) {
  if (!tc) return;
  const isFailed = tc.verdict !== "AC";

  if (elements.subDetailStderrGroup && elements.subDetailStderrText) {
    if (tc.stderr_preview) {
      elements.subDetailStderrGroup.style.display = "flex";
      if (elements.subDetailStderrLabel) {
        elements.subDetailStderrLabel.textContent = `Full Standard Error / Traceback (${tc.test_name})`;
      }
      elements.subDetailStderrText.textContent = tc.stderr_preview;
    } else {
      elements.subDetailStderrGroup.style.display = "none";
    }
  }

  if (elements.subDetailDiffGroup && elements.subDetailDiffText) {
    if (isFailed && tc.diff_message) {
      elements.subDetailDiffGroup.style.display = "flex";
      elements.subDetailDiffText.textContent = tc.diff_message;
    } else {
      elements.subDetailDiffGroup.style.display = "none";
    }
  }

  if (elements.subDetailInputText) {
    elements.subDetailInputText.textContent = tc.input_preview || "(empty stdin)";
  }
  if (elements.subDetailOutputLabel) {
    elements.subDetailOutputLabel.textContent = isFailed ? `Output (${tc.verdict})` : "Output";
  }
  if (elements.subDetailOutputText) {
    elements.subDetailOutputText.textContent = tc.actual_preview || "(empty stdout)";
  }
  if (elements.subDetailExpectedGroup && elements.subDetailExpectedText) {
    if (tc.expected_preview !== undefined && tc.expected_preview !== null) {
      elements.subDetailExpectedGroup.style.display = "flex";
      elements.subDetailExpectedText.textContent = tc.expected_preview || "(empty expected)";
    } else {
      elements.subDetailExpectedGroup.style.display = "none";
    }
  }
}

// =====================================================================
// LeetCode-Style Console Toggle & Dual Resizers
// =====================================================================

function toggleConsole(forceOpen = null) {
  const isCurrentlyCollapsed = elements.paneConsole.classList.contains("collapsed");
  const shouldOpen = forceOpen !== null ? forceOpen : isCurrentlyCollapsed;

  if (shouldOpen) {
    elements.paneConsole.classList.remove("collapsed");
    const h = state.consoleHeight || 240;
    elements.paneConsole.style.flex = `0 0 ${h}px`;
    if (elements.resizerConsole) elements.resizerConsole.classList.remove("hidden");
    if (elements.consoleChevronIcon) {
      elements.consoleChevronIcon.innerHTML = '<i data-lucide="chevron-down"></i>';
    }
    state.isConsoleOpen = true;
  } else {
    elements.paneConsole.classList.add("collapsed");
    elements.paneConsole.style.flex = "0 0 44px";
    if (elements.resizerConsole) elements.resizerConsole.classList.add("hidden");
    if (elements.consoleChevronIcon) {
      elements.consoleChevronIcon.innerHTML = '<i data-lucide="chevron-up"></i>';
    }
    state.isConsoleOpen = false;
  }
  refreshIcons();
  if (state.monacoEditor) {
    setTimeout(() => state.monacoEditor.layout(), 60);
  }
}

function initResizers() {
  let isDraggingSidebar = false;
  let isDraggingCols = false;
  let isDraggingConsole = false;

  if (elements.resizerSidebar) {
    elements.resizerSidebar.addEventListener("mousedown", () => {
      isDraggingSidebar = true;
      elements.resizerSidebar.classList.add("resizing");
      if (elements.pdfViewer) elements.pdfViewer.style.pointerEvents = "none";
      document.body.style.cursor = "col-resize";
    });
  }

  if (elements.resizerCols) {
    elements.resizerCols.addEventListener("mousedown", () => {
      isDraggingCols = true;
      elements.resizerCols.classList.add("resizing");
      if (elements.pdfViewer) elements.pdfViewer.style.pointerEvents = "none";
      document.body.style.cursor = "col-resize";
    });
  }

  if (elements.resizerConsole) {
    elements.resizerConsole.addEventListener("mousedown", () => {
      isDraggingConsole = true;
      elements.resizerConsole.classList.add("resizing");
      if (elements.pdfViewer) elements.pdfViewer.style.pointerEvents = "none";
      document.body.style.cursor = "row-resize";
    });
  }

  document.addEventListener("mousemove", (e) => {
    if (!isDraggingSidebar && !isDraggingCols && !isDraggingConsole) return;
    const totalWidth = window.innerWidth;

    if (isDraggingSidebar && elements.paneSidebar) {
      const rect = elements.paneSidebar.getBoundingClientRect();
      const dockRight = state.layout && state.layout.sidebarDock === "right";
      const rawWidth = dockRight ? (rect.right - e.clientX) : (e.clientX - rect.left);
      const newSidebarW = Math.max(190, Math.min(rawWidth, Math.min(380, totalWidth * 0.35)));
      elements.paneSidebar.style.flex = `0 0 ${newSidebarW}px`;
      state.layout.sidebarWidth = Math.round(newSidebarW);
    } else if (isDraggingCols && elements.panePdf) {
      const pdfRect = elements.panePdf.getBoundingClientRect();
      const swapped = Boolean(state.layout && state.layout.swapPanes);
      const rawPdfW = swapped ? (pdfRect.right - e.clientX) : (e.clientX - pdfRect.left);
      const newWidth = Math.max(260, Math.min(rawPdfW, totalWidth * 0.72));
      elements.panePdf.style.flex = `0 0 ${newWidth}px`;
      state.layout.statementWidth = Math.round(newWidth);
    } else if (isDraggingConsole && elements.workspaceRight) {
      const rect = elements.workspaceRight.getBoundingClientRect();
      const newHeight = Math.max(120, Math.min(rect.bottom - e.clientY, rect.height * 0.85));
      elements.paneConsole.style.flex = `0 0 ${newHeight}px`;
      state.consoleHeight = newHeight;
    }
  });

  document.addEventListener("mouseup", () => {
    if (isDraggingSidebar || isDraggingCols || isDraggingConsole) {
      isDraggingSidebar = false;
      isDraggingCols = false;
      isDraggingConsole = false;
      if (elements.resizerSidebar) elements.resizerSidebar.classList.remove("resizing");
      if (elements.resizerCols) elements.resizerCols.classList.remove("resizing");
      if (elements.resizerConsole) elements.resizerConsole.classList.remove("resizing");
      if (elements.pdfViewer) elements.pdfViewer.style.pointerEvents = "auto";
      document.body.style.cursor = "default";
      if (state.monacoEditor) {
        state.monacoEditor.layout();
      }
      scheduleUserStateSave();
    }
  });
}

// =====================================================================
// Per-Contest & Per-Question Timers (Persisted per User / Session)
// =====================================================================

function getTimersStorageKey() {
  return `localcp_timers_${getActiveScopeKey()}`;
}

function loadTimersMap() {
  try {
    const raw = localStorage.getItem(getTimersStorageKey());
    if (raw) {
      const parsed = JSON.parse(raw);
      if (parsed && typeof parsed === "object") {
        state.timer.mode = parsed.mode === "contest" ? "contest" : "practice";
        state.timer.contests = parsed.contests && typeof parsed.contests === "object" ? parsed.contests : {};
      }
    }
  } catch (e) {
    state.timer.contests = {};
  }
}

function saveTimersMap(syncDelayMs = 4000) {
  try {
    localStorage.setItem(
      getTimersStorageKey(),
      JSON.stringify({
        mode: state.timer.mode,
        contests: state.timer.contests,
      })
    );
    scheduleUserStateSave(syncDelayMs);
  } catch (e) {}
}

function ensureContestTimer(contestId = state.activeContestId) {
  if (!contestId) return null;
  if (!state.timer.contests[contestId] || typeof state.timer.contests[contestId] !== "object") {
    state.timer.contests[contestId] = {
      contestElapsedSec: 0,
      countdownTargetSec: state.timer.countdownTargetSec,
      countdownRemainingSec: state.timer.countdownTargetSec,
      penaltyRule: "icpc",
      ended: false,
      endedReason: null,
      endedAtSec: null,
      completed: false,
      completedAtSec: null,
      problems: {},
    };
  }
  const cTimer = state.timer.contests[contestId];
  if (typeof cTimer.contestElapsedSec !== "number") cTimer.contestElapsedSec = 0;
  if (typeof cTimer.countdownTargetSec !== "number" || cTimer.countdownTargetSec < 60) {
    cTimer.countdownTargetSec = state.timer.countdownTargetSec;
  }
  if (typeof cTimer.countdownRemainingSec !== "number") cTimer.countdownRemainingSec = cTimer.countdownTargetSec;
  if (cTimer.penaltyRule !== "icpc" && cTimer.penaltyRule !== "none") cTimer.penaltyRule = "icpc";
  if (typeof cTimer.ended !== "boolean") cTimer.ended = false;
  if (cTimer.endedReason === undefined) cTimer.endedReason = null;
  if (cTimer.endedAtSec === undefined) cTimer.endedAtSec = null;
  if (!cTimer.problems || typeof cTimer.problems !== "object") cTimer.problems = {};
  return cTimer;
}

function ensureProblemTimer(contestId = state.activeContestId, problemId = state.activeProblemId) {
  if (!contestId || !problemId) return null;
  const cTimer = ensureContestTimer(contestId);
  if (!cTimer.problems[problemId] || typeof cTimer.problems[problemId] !== "object") {
    cTimer.problems[problemId] = {
      elapsedSec: 0,
      solved: false,
      solvedAtSec: null,
      contestAtSolveSec: null,
      wrongAttempts: 0,
      lastAttemptVerdict: null,
    };
  }
  const pTimer = cTimer.problems[problemId];
  if (typeof pTimer.wrongAttempts !== "number" || pTimer.wrongAttempts < 0) pTimer.wrongAttempts = 0;
  if (pTimer.lastAttemptVerdict === undefined) pTimer.lastAttemptVerdict = null;
  return pTimer;
}

function getContestProblemsForTimer(contestId = state.activeContestId) {
  const contestMeta = state.contestMeta && state.contestMeta.contest_id === contestId
    ? state.contestMeta
    : (state.contests || []).find((c) => c.contest_id === contestId);
  return contestMeta && Array.isArray(contestMeta.problems) ? contestMeta.problems : [];
}

function computeVirtualContestStats(contestId = state.activeContestId) {
  const cTimer = contestId ? ensureContestTimer(contestId) : null;
  const problems = getContestProblemsForTimer(contestId);
  const penaltyPerWrong = !cTimer || cTimer.penaltyRule !== "none" ? 20 : 0;

  let solvedCount = 0;
  let totalPenaltyMin = 0;
  let totalWrongAttempts = 0;
  let questionSumSec = 0;

  problems.forEach((p) => {
    const pTimer = ensureProblemTimer(contestId, p.problem_id);
    questionSumSec += Number(pTimer.elapsedSec || 0);
    const wrong = Number(pTimer.wrongAttempts || 0);
    totalWrongAttempts += wrong;
    if (pTimer.solved) {
      solvedCount++;
      const solveMin = Math.floor(Math.max(0, Number(pTimer.contestAtSolveSec || 0)) / 60);
      totalPenaltyMin += solveMin + (wrong * penaltyPerWrong);
    }
  });

  return {
    totalProblems: problems.length,
    solvedCount,
    totalPenaltyMin,
    totalWrongAttempts,
    questionSumSec,
    penaltyPerWrong,
  };
}

function recordWrongAttemptInTimer(contestId, problemId, verdict) {
  if (!contestId || !problemId || state.timer.mode !== "contest") return;
  if (!verdict || verdict === "AC" || verdict === "CE") return;
  const cTimer = ensureContestTimer(contestId);
  const pTimer = ensureProblemTimer(contestId, problemId);
  if (!cTimer || !pTimer || pTimer.solved || cTimer.ended) return;

  pTimer.wrongAttempts = Number(pTimer.wrongAttempts || 0) + 1;
  pTimer.lastAttemptVerdict = verdict;
  saveTimersMap();
  updateTimerDisplay();
  if (elements.timerBreakdownModal && elements.timerBreakdownModal.style.display === "flex") {
    renderTimerBreakdownModal();
  }
}

function syncContestSolvedFromStatuses() {
  if (!state.activeContestId || !state.contestMeta || !state.contestMeta.problems) return;
  const cTimer = ensureContestTimer(state.activeContestId);
  let allSolved = state.contestMeta.problems.length > 0;
  state.contestMeta.problems.forEach((p) => {
    const pTimer = ensureProblemTimer(state.activeContestId, p.problem_id);
    // Clean up any prior fabricated solved state that had no recorded contest split
    if (pTimer.solved && (pTimer.contestAtSolveSec === null || pTimer.contestAtSolveSec === undefined)) {
      pTimer.solved = false;
      pTimer.solvedAtSec = null;
    }
    if (!pTimer.solved) {
      allSolved = false;
    }
  });
  cTimer.completed = allSolved;
  if (!allSolved) {
    cTimer.completedAtSec = null;
  } else if (cTimer.completedAtSec === null) {
    cTimer.completedAtSec = cTimer.contestElapsedSec;
  }
  saveTimersMap();
}

function markProblemSolvedInTimer(contestId, problemId) {
  if (!contestId || !problemId) return;
  const cTimer = ensureContestTimer(contestId);
  const pTimer = ensureProblemTimer(contestId, problemId);
  // Preserve frozen standings if the virtual contest round already ended
  if (cTimer.ended && state.timer.mode === "contest") return;

  if (!pTimer.solved) {
    pTimer.solved = true;
    pTimer.solvedAtSec = pTimer.elapsedSec;
    pTimer.contestAtSolveSec = cTimer.contestElapsedSec;
    pTimer.lastAttemptVerdict = "AC";
  }

  const problems = getContestProblemsForTimer(contestId);
  if (problems.length > 0) {
    const everySolved = problems.every((p) => {
      const pt = ensureProblemTimer(contestId, p.problem_id);
      return Boolean(pt && pt.solved);
    });
    cTimer.completed = everySolved;
    if (everySolved) {
      cTimer.completedAtSec = cTimer.contestElapsedSec;
      if (state.timer.mode === "contest") {
        finishContestRound("all_solved", { contestId });
        return;
      }
      if (state.timer.isRunning && contestId === state.activeContestId) {
        pauseTimer();
      }
    } else {
      cTimer.completedAtSec = null;
    }
  }

  saveTimersMap();
  updateTimerDisplay();
  if (elements.timerBreakdownModal && elements.timerBreakdownModal.style.display === "flex") {
    renderTimerBreakdownModal();
  }
}

function formatDuration(totalSec, alwaysShowHours = true) {
  const sec = Math.max(0, Math.floor(Number(totalSec) || 0));
  const h = Math.floor(sec / 3600);
  const m = Math.floor((sec % 3600) / 60);
  const s = sec % 60;
  if (!alwaysShowHours && h === 0) {
    return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
  }
  return `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}

function initTimer() {
  loadTimersMap();
  setContestMode(state.timer.mode, { skipSave: true });
  updateTimerDisplay();

  if (elements.btnModePractice) {
    elements.btnModePractice.addEventListener("click", () => setContestMode("practice"));
  }
  if (elements.btnModeContest) {
    elements.btnModeContest.addEventListener("click", () => setContestMode("contest"));
  }
  if (elements.btnTimerToggle) {
    elements.btnTimerToggle.addEventListener("click", toggleTimer);
  }
  if (elements.btnTimerReset) {
    elements.btnTimerReset.addEventListener("click", resetActiveQuestionTimer);
  }
  if (elements.btnTimerMode) {
    elements.btnTimerMode.addEventListener("click", switchTimerMode);
  }
  if (elements.btnTimerBreakdown) {
    elements.btnTimerBreakdown.addEventListener("click", openTimerBreakdownModal);
  }
  if (elements.btnCloseTimerModal && elements.timerBreakdownModal) {
    elements.btnCloseTimerModal.addEventListener("click", () => {
      elements.timerBreakdownModal.style.display = "none";
    });
    elements.timerBreakdownModal.addEventListener("click", (e) => {
      if (e.target === elements.timerBreakdownModal) {
        elements.timerBreakdownModal.style.display = "none";
      }
    });
  }
  if (elements.btnResetContestTimer) {
    elements.btnResetContestTimer.addEventListener("click", () => resetContestTimer());
  }
  if (elements.contestScorePill) {
    elements.contestScorePill.addEventListener("click", openTimerBreakdownModal);
  }
  if (elements.btnVcStartPause) {
    elements.btnVcStartPause.addEventListener("click", () => {
      toggleTimer();
      renderTimerBreakdownModal();
    });
  }
  if (elements.btnVcFinish) {
    elements.btnVcFinish.addEventListener("click", () => {
      if (confirm("Finish this Virtual Contest round now and freeze final standings?")) {
        finishContestRound("finished");
      }
    });
  }
  if (elements.btnVcUpsolve) {
    elements.btnVcUpsolve.addEventListener("click", switchToUpsolveMode);
  }
  if (elements.vcPresetBtns && elements.vcPresetBtns.length > 0) {
    elements.vcPresetBtns.forEach((btn) => {
      btn.addEventListener("click", () => {
        const mins = parseInt(btn.dataset.vcMinutes || "120", 10);
        applyContestDurationMinutes(mins);
      });
    });
  }
  if (elements.vcCustomMinutes) {
    elements.vcCustomMinutes.addEventListener("change", () => {
      applyContestDurationMinutes(parseInt(elements.vcCustomMinutes.value || "120", 10));
    });
  }
  if (elements.vcPenaltySelect) {
    elements.vcPenaltySelect.addEventListener("change", () => {
      setContestPenaltyRule(elements.vcPenaltySelect.value);
    });
  }

  window.addEventListener("beforeunload", () => {
    saveTimersMap(0);
    if (_userStatePendingSync || state.authUser) {
      saveUserStateToServer({ keepalive: true });
    }
    if (_checklistPendingSync) {
      saveChecklist({ syncServer: true, keepalive: true });
    }
  });
}

function toggleTimer() {
  if (state.timer.isRunning) {
    pauseTimer();
  } else {
    startTimer();
  }
}

function startTimer() {
  if (state.timer.isRunning || !state.activeContestId) return;
  const cTimer = ensureContestTimer(state.activeContestId);
  if (cTimer && (cTimer.completed || (state.timer.mode === "contest" && (cTimer.ended || cTimer.countdownRemainingSec <= 0)))) {
    if (state.timer.mode === "contest" && !cTimer.ended && cTimer.countdownRemainingSec <= 0) {
      finishContestRound("timeout");
    } else {
      openTimerBreakdownModal();
    }
    return;
  }
  if (state.activeProblemId) {
    ensureProblemTimer(state.activeContestId, state.activeProblemId);
  }

  state.timer.isRunning = true;
  if (elements.contestTimer) elements.contestTimer.classList.add("running");
  if (elements.timerToggleIcon) elements.timerToggleIcon.setAttribute("data-lucide", "pause");
  refreshIcons();

  state.timer.intervalId = setInterval(() => {
    if (!state.activeContestId) return;
    const activeContestTimer = ensureContestTimer(state.activeContestId);
    if (!activeContestTimer) return;

    if (state.timer.mode === "practice") {
      if (!activeContestTimer.completed) {
        activeContestTimer.contestElapsedSec++;
      }
    } else {
      if (!activeContestTimer.completed && !activeContestTimer.ended) {
        activeContestTimer.contestElapsedSec++;
      }
      if (activeContestTimer.countdownRemainingSec > 1) {
        activeContestTimer.countdownRemainingSec--;
      } else {
        activeContestTimer.countdownRemainingSec = 0;
        finishContestRound("timeout");
        return;
      }
    }

    if (state.activeProblemId) {
      const pTimer = ensureProblemTimer(state.activeContestId, state.activeProblemId);
      if (pTimer && !pTimer.solved && !(state.timer.mode === "contest" && activeContestTimer.ended)) {
        pTimer.elapsedSec++;
      }
    }

    saveTimersMap();
    updateTimerDisplay();
    if (elements.timerBreakdownModal && elements.timerBreakdownModal.style.display === "flex") {
      renderTimerBreakdownModal();
    }
  }, 1000);
}

function finishContestRound(reason = "finished", { contestId = state.activeContestId, openModal = true } = {}) {
  if (!contestId) return;
  const cTimer = ensureContestTimer(contestId);
  cTimer.ended = true;
  cTimer.endedReason = reason;
  cTimer.endedAtSec = cTimer.contestElapsedSec;
  if (state.timer.isRunning && contestId === state.activeContestId) {
    pauseTimer();
  }
  saveTimersMap();
  updateTimerDisplay();
  if (openModal && contestId === state.activeContestId) {
    openTimerBreakdownModal();
  } else if (elements.timerBreakdownModal && elements.timerBreakdownModal.style.display === "flex") {
    renderTimerBreakdownModal();
  }
}

function applyContestDurationMinutes(rawMinutes, contestId = state.activeContestId) {
  if (!contestId) return;
  const mins = Math.max(1, Math.min(600, Math.round(Number(rawMinutes) || 120)));
  const targetSec = mins * 60;
  const cTimer = ensureContestTimer(contestId);
  if (cTimer.ended && cTimer.endedReason === "timeout") {
    return;
  }
  cTimer.countdownTargetSec = targetSec;
  cTimer.countdownRemainingSec = Math.max(0, targetSec - cTimer.contestElapsedSec);
  saveTimersMap();
  updateTimerDisplay();
  if (elements.timerBreakdownModal && elements.timerBreakdownModal.style.display === "flex") {
    renderTimerBreakdownModal();
  }
}

function setContestPenaltyRule(rule, contestId = state.activeContestId) {
  if (!contestId) return;
  const cTimer = ensureContestTimer(contestId);
  cTimer.penaltyRule = rule === "none" ? "none" : "icpc";
  saveTimersMap();
  updateTimerDisplay();
  if (elements.timerBreakdownModal && elements.timerBreakdownModal.style.display === "flex") {
    renderTimerBreakdownModal();
  }
}

function switchToUpsolveMode() {
  setContestMode("practice");
  if (elements.timerBreakdownModal) {
    elements.timerBreakdownModal.style.display = "none";
  }
}

function pauseTimer() {
  state.timer.isRunning = false;
  if (state.timer.intervalId) clearInterval(state.timer.intervalId);
  state.timer.intervalId = null;
  if (elements.contestTimer) elements.contestTimer.classList.remove("running");
  if (elements.timerToggleIcon) elements.timerToggleIcon.setAttribute("data-lucide", "play");
  saveTimersMap();
  refreshIcons();
}

function resetQuestionTimer(contestId = state.activeContestId, problemId = state.activeProblemId) {
  if (!contestId || !problemId) return;
  const cTimer = ensureContestTimer(contestId);
  const pTimer = ensureProblemTimer(contestId, problemId);
  pTimer.elapsedSec = 0;
  pTimer.solved = false;
  pTimer.solvedAtSec = null;
  pTimer.contestAtSolveSec = null;
  pTimer.wrongAttempts = 0;
  pTimer.lastAttemptVerdict = null;
  cTimer.completed = false;
  cTimer.completedAtSec = null;
  if (cTimer.endedReason === "all_solved") {
    cTimer.ended = false;
    cTimer.endedReason = null;
    cTimer.endedAtSec = null;
  }
  saveTimersMap();
  updateTimerDisplay();
  if (elements.timerBreakdownModal && elements.timerBreakdownModal.style.display === "flex") {
    renderTimerBreakdownModal();
  }
}

function resetActiveQuestionTimer() {
  if (!state.activeContestId || !state.activeProblemId) return;
  resetQuestionTimer(state.activeContestId, state.activeProblemId);
}

function resetContestTimer(contestId = state.activeContestId) {
  if (!contestId) return;
  if (!confirm("Reset the Virtual Contest Timer, penalty count, and all individual question timers for this contest?")) {
    return;
  }
  const prev = ensureContestTimer(contestId);
  const keptTarget = prev ? prev.countdownTargetSec : state.timer.countdownTargetSec;
  const keptRule = prev ? prev.penaltyRule : "icpc";
  pauseTimer();
  state.timer.contests[contestId] = {
    contestElapsedSec: 0,
    countdownTargetSec: keptTarget,
    countdownRemainingSec: keptTarget,
    penaltyRule: keptRule,
    ended: false,
    endedReason: null,
    endedAtSec: null,
    completed: false,
    completedAtSec: null,
    problems: {},
  };
  saveTimersMap();
  updateTimerDisplay();
  if (elements.timerBreakdownModal && elements.timerBreakdownModal.style.display === "flex") {
    renderTimerBreakdownModal();
  }
}

function applyContestModeVisibility() {
  const isContest = state.timer.mode === "contest";
  const cTimer = state.activeContestId ? ensureContestTimer(state.activeContestId) : null;
  if (elements.btnModePractice) {
    elements.btnModePractice.classList.toggle("active", !isContest);
  }
  if (elements.btnModeContest) {
    elements.btnModeContest.classList.toggle("active", isContest);
  }
  if (elements.timerModeBadge) {
    const targetMins = cTimer ? Math.round((cTimer.countdownTargetSec || 7200) / 60) : 120;
    elements.timerModeBadge.textContent = isContest ? `Mode: Virtual (${targetMins}m)` : "Mode: Practice";
  }
  if (elements.btnLeftTabSolution) {
    elements.btnLeftTabSolution.style.display = isContest ? "none" : "inline-flex";
    elements.btnLeftTabSolution.setAttribute("aria-hidden", isContest ? "true" : "false");
  }
  if (isContest && state.leftTab === "solution") {
    setLeftTab("description");
  } else if (!isContest && state.leftTab === "solution") {
    loadAndRenderOfficialSolution();
  }
  if (isContest && state.activeRefPath && state.activeRefPath.startsWith("accepted/")) {
    state.activeRefPath = null;
    if (elements.refSubmissionSelect) elements.refSubmissionSelect.value = "";
    loadActiveCode(true);
  }
  if (state.activeProblem) {
    populateReferenceSelector(state.activeProblem.reference_submissions);
  }
}

function setContestMode(mode, { skipSave = false } = {}) {
  state.timer.mode = mode === "contest" ? "contest" : "practice";
  applyContestModeVisibility();
  if (!skipSave) saveTimersMap();
  updateTimerDisplay();
}

function switchTimerMode() {
  setContestMode(state.timer.mode === "practice" ? "contest" : "practice");
}

function updateTimerDisplay() {
  const cTimer = state.activeContestId ? ensureContestTimer(state.activeContestId) : null;
  const pTimer = (state.activeContestId && state.activeProblemId)
    ? ensureProblemTimer(state.activeContestId, state.activeProblemId)
    : null;
  const isContest = state.timer.mode === "contest";

  if (elements.contestTimerTag) {
    if (isContest) {
      elements.contestTimerTag.textContent = cTimer && cTimer.ended ? "Ended" : "Virtual";
    } else {
      elements.contestTimerTag.textContent = "Contest";
    }
  }

  if (elements.timerModeBadge) {
    const targetMins = cTimer ? Math.round((cTimer.countdownTargetSec || 7200) / 60) : 120;
    elements.timerModeBadge.textContent = isContest ? `Mode: Virtual (${targetMins}m)` : "Mode: Practice";
  }

  if (elements.timerDisplay) {
    const shownContestSec = cTimer
      ? (isContest ? cTimer.countdownRemainingSec : cTimer.contestElapsedSec)
      : 0;
    elements.timerDisplay.textContent = formatDuration(shownContestSec, true);
  }

  if (elements.questionTimerLabel) {
    const shortName = state.activeProblem && state.activeProblem.short_name
      ? state.activeProblem.short_name
      : "-";
    elements.questionTimerLabel.textContent = `Q·${shortName}`;
  }
  if (elements.questionTimerDisplay) {
    const qSec = pTimer ? pTimer.elapsedSec : 0;
    elements.questionTimerDisplay.textContent = formatDuration(qSec, false);
  }
  if (elements.questionTimerSegment) {
    elements.questionTimerSegment.classList.toggle("is-solved", Boolean(pTimer && pTimer.solved));
  }

  if (elements.contestScorePill) {
    const showScorePill = Boolean(state.activeContestId && (isContest || (cTimer && cTimer.ended)));
    elements.contestScorePill.style.display = showScorePill ? "inline-flex" : "none";
    if (showScorePill) {
      const stats = computeVirtualContestStats(state.activeContestId);
      const statusSuffix = cTimer && cTimer.ended ? " ✓" : "";
      elements.contestScorePill.textContent = `${stats.solvedCount}/${stats.totalProblems} · ${stats.totalPenaltyMin}m${statusSuffix}`;
    }
  }

  if (elements.contestTimer) {
    elements.contestTimer.classList.toggle("is-completed", Boolean(cTimer && cTimer.completed));
    elements.contestTimer.classList.toggle("is-ended", Boolean(cTimer && cTimer.ended));
    if (cTimer && isContest && !cTimer.ended && !cTimer.completed) {
      const rem = cTimer.countdownRemainingSec;
      if (rem < 300) {
        elements.contestTimer.classList.add("danger");
        elements.contestTimer.classList.remove("warning");
      } else if (rem < 900) {
        elements.contestTimer.classList.add("warning");
        elements.contestTimer.classList.remove("danger");
      } else {
        elements.contestTimer.classList.remove("warning", "danger");
      }
    } else {
      elements.contestTimer.classList.remove("warning", "danger");
    }
  }
}

function openTimerBreakdownModal() {
  if (!elements.timerBreakdownModal) return;
  renderTimerBreakdownModal();
  elements.timerBreakdownModal.style.display = "flex";
  refreshIcons();
}

function renderTimerBreakdownModal() {
  if (!elements.timerBreakdownList || !state.activeContestId) return;
  const cTimer = ensureContestTimer(state.activeContestId);
  const problems = getContestProblemsForTimer(state.activeContestId);
  const stats = computeVirtualContestStats(state.activeContestId);
  const isContest = state.timer.mode === "contest";
  const targetMins = Math.round((cTimer.countdownTargetSec || 7200) / 60);

  if (elements.timerModalTitle) {
    const title = state.contestMeta ? state.contestMeta.title : state.activeContestId;
    elements.timerModalTitle.textContent = `${isContest ? "Virtual Contest" : "Time Breakdown"} — ${title}`;
  }

  // Ended / Completed summary banner
  if (elements.vcEndedBanner) {
    const showBanner = Boolean(cTimer.ended || cTimer.completed);
    elements.vcEndedBanner.style.display = showBanner ? "flex" : "none";
    elements.vcEndedBanner.classList.toggle("is-timeout", cTimer.endedReason === "timeout");
    if (showBanner && elements.vcEndedTitle && elements.vcEndedSubtitle) {
      if (cTimer.endedReason === "timeout") {
        elements.vcEndedTitle.textContent = "Time Up — Virtual Contest Ended";
      } else if (cTimer.endedReason === "all_solved" || cTimer.completed) {
        elements.vcEndedTitle.textContent = "All Problems Solved — Round Complete!";
      } else {
        elements.vcEndedTitle.textContent = "Virtual Contest Finished";
      }
      elements.vcEndedSubtitle.textContent =
        `Final Score: ${stats.solvedCount} / ${stats.totalProblems} Solved • ${stats.totalPenaltyMin} min ICPC penalty (${stats.totalWrongAttempts} wrong submit${stats.totalWrongAttempts === 1 ? "" : "s"}).`;
    }
    if (elements.btnVcUpsolve) {
      elements.btnVcUpsolve.style.display = isContest ? "inline-flex" : "none";
    }
  }

  // Setup presets & penalty rule controls
  if (elements.vcSetupBar) {
    const roundLocked = Boolean(cTimer.ended);
    if (elements.vcPresetBtns) {
      elements.vcPresetBtns.forEach((btn) => {
        const mins = parseInt(btn.dataset.vcMinutes || "0", 10);
        btn.classList.toggle("active", mins === targetMins);
        btn.disabled = roundLocked;
      });
    }
    if (elements.vcCustomMinutes) {
      elements.vcCustomMinutes.value = String(targetMins);
      elements.vcCustomMinutes.disabled = roundLocked;
    }
    if (elements.vcPenaltySelect) {
      elements.vcPenaltySelect.value = cTimer.penaltyRule === "none" ? "none" : "icpc";
      elements.vcPenaltySelect.disabled = roundLocked;
    }
  }

  // 4-Card Summary Grid
  if (elements.modalSolvedProgress) {
    const suffix = cTimer.completed ? " (ALL AC)" : (cTimer.ended ? " (Ended)" : "");
    elements.modalSolvedProgress.textContent = `${stats.solvedCount} / ${stats.totalProblems}${suffix}`;
  }
  if (elements.modalVcPenalty) {
    elements.modalVcPenalty.textContent = `${stats.totalPenaltyMin} min`;
  }
  if (elements.modalContestClockLabel) {
    elements.modalContestClockLabel.textContent = isContest
      ? `Remaining (${formatDuration(cTimer.contestElapsedSec, false)} used)`
      : "Contest Elapsed";
  }
  if (elements.modalContestTotal) {
    elements.modalContestTotal.textContent = isContest
      ? formatDuration(cTimer.countdownRemainingSec, true)
      : formatDuration(cTimer.contestElapsedSec, true);
  }
  if (elements.modalQuestionsSum) {
    elements.modalQuestionsSum.textContent = formatDuration(stats.questionSumSec, true);
  }

  // Footer controls
  if (elements.btnVcStartPause && elements.vcStartPauseLabel) {
    if (cTimer.ended || cTimer.completed) {
      elements.btnVcStartPause.disabled = true;
      elements.vcStartPauseLabel.textContent = "Round Ended";
    } else {
      elements.btnVcStartPause.disabled = false;
      elements.vcStartPauseLabel.textContent = state.timer.isRunning ? "Pause" : (cTimer.contestElapsedSec > 0 ? "Resume Round" : "Start Round");
    }
  }
  if (elements.btnVcFinish) {
    const canFinish = Boolean(isContest && !cTimer.ended && !cTimer.completed && (cTimer.contestElapsedSec > 0 || state.timer.isRunning));
    elements.btnVcFinish.style.display = canFinish ? "inline-flex" : "none";
  }

  // Horizontal ICPC Standings Matrix
  if (elements.vcScoreboardStrip) {
    elements.vcScoreboardStrip.innerHTML = "";
    problems.forEach((p) => {
      const pTimer = ensureProblemTimer(state.activeContestId, p.problem_id);
      const wrong = Number(pTimer.wrongAttempts || 0);
      const isSolved = Boolean(pTimer.solved);
      const isActive = p.problem_id === state.activeProblemId;

      let cellState = "";
      let scoreStr = ".";
      let subTime = formatDuration(pTimer.elapsedSec, false);

      if (isSolved) {
        cellState = " is-ac";
        scoreStr = wrong > 0 ? `+${wrong}` : "+";
        const solveMin = Math.floor(Math.max(0, Number(pTimer.contestAtSolveSec || 0)) / 60);
        subTime = `${solveMin}m`;
      } else if (wrong > 0) {
        cellState = " is-wrong";
        scoreStr = `-${wrong}`;
      }

      const cell = document.createElement("button");
      cell.type = "button";
      cell.className = `vc-cell${cellState}${isActive ? " is-active" : ""}`;
      cell.title = `Jump to ${p.short_name}. ${p.name}`;
      cell.innerHTML = `
        <span class="vc-cell-letter">${escapeHtml(p.short_name)}</span>
        <span class="vc-cell-score">${escapeHtml(scoreStr)}</span>
        <span class="vc-cell-time">${escapeHtml(subTime)}</span>
      `;
      cell.addEventListener("click", async () => {
        elements.timerBreakdownModal.style.display = "none";
        if (p.problem_id !== state.activeProblemId) {
          await selectProblem(p.problem_id);
        }
      });
      elements.vcScoreboardStrip.appendChild(cell);
    });
  }

  // Per-question breakdown list
  elements.timerBreakdownList.innerHTML = "";
  problems.forEach((p) => {
    const pTimer = ensureProblemTimer(state.activeContestId, p.problem_id);
    const statusData = state.problemStatuses[p.problem_id];
    const isActive = p.problem_id === state.activeProblemId;
    const isSolved = Boolean(pTimer.solved);
    const wrong = Number(pTimer.wrongAttempts || 0);

    let badgeHtml = `<span class="verdict-badge verdict-empty">Pending</span>`;
    if (isSolved) {
      badgeHtml = `<span class="verdict-badge verdict-ac">AC</span>`;
    } else if (statusData && statusData.verdict) {
      badgeHtml = `<span class="verdict-badge ${getVerdictClass(statusData.verdict)}">${escapeHtml(statusData.verdict)}</span>`;
    }

    const wrongHtml = wrong > 0
      ? `<span class="vc-wrong-chip" title="Wrong submissions before AC (+${wrong * stats.penaltyPerWrong}m if solved)">-${wrong}${stats.penaltyPerWrong > 0 ? ` (+${wrong * stats.penaltyPerWrong}m)` : ""}</span>`
      : "";

    const splitText = isSolved && pTimer.contestAtSolveSec !== null && pTimer.contestAtSolveSec !== undefined
      ? `Solved @ ${formatDuration(pTimer.contestAtSolveSec, true)}`
      : (isActive && state.timer.isRunning && !isSolved ? "Running..." : (isSolved ? "Solved" : ""));

    const row = document.createElement("div");
    row.className = `timer-q-row${isActive ? " active-row" : ""}`;
    row.innerHTML = `
      <div class="timer-q-main" title="Jump to ${escapeHtml(p.name)}">
        <span class="timer-q-letter">${escapeHtml(p.short_name)}</span>
        <span class="timer-q-name">${escapeHtml(p.name)}</span>
        ${badgeHtml}
        ${wrongHtml}
      </div>
      <div class="timer-q-meta">
        ${splitText ? `<span class="timer-q-split">${escapeHtml(splitText)}</span>` : ""}
        <span class="timer-q-time">${formatDuration(pTimer.elapsedSec, false)}</span>
        <button type="button" class="btn btn-xs btn-outline-subtle btn-reset-q-timer" title="Reset Question ${escapeHtml(p.short_name)} Timer">Reset</button>
      </div>
    `;

    row.querySelector(".timer-q-main").addEventListener("click", async () => {
      elements.timerBreakdownModal.style.display = "none";
      if (p.problem_id !== state.activeProblemId) {
        await selectProblem(p.problem_id);
      }
    });

    row.querySelector(".btn-reset-q-timer").addEventListener("click", (e) => {
      e.stopPropagation();
      resetQuestionTimer(state.activeContestId, p.problem_id);
    });

    elements.timerBreakdownList.appendChild(row);
  });
}
// =====================================================================

async function fetchToolchainStatus() {
  try {
    const res = await fetch("/api/system/status");
    if (!res.ok) throw new Error("Failed to query toolchains");
    const data = await res.json();
    state.systemStatus = data;
    renderToolchainsModal(data);
    updateOnboardingSummary(data);

    // Update topbar summary
    const pyOk = data.compilers.python && data.compilers.python.available;
    const javaOk = data.compilers.java && data.compilers.java.available;
    const parts = [];
    if (pyOk) parts.push("Python");
    if (javaOk) parts.push("Java");
    elements.toolchainSummaryText.textContent = parts.length > 0 ? `${parts.join("/")} Ready` : "Toolchains Missing";
  } catch (err) {
    elements.toolchainSummaryText.textContent = "Toolchains Error";
  }
}

function updateOnboardingSummary(data, folderCountOverride = null) {
  if (!elements.practiceOnboardingCard) return;
  let dismissed = false;
  try {
    dismissed = localStorage.getItem("localcp_onboarding_dismissed") === "1";
  } catch (e) {}

  const comps = (data && data.compilers) || {};
  const cppOk = Boolean(comps.cpp && comps.cpp.available);
  const pyOk = Boolean(comps.python && comps.python.available);
  const javaOk = Boolean(comps.java && comps.java.available);

  if (elements.onboardingToolchainsSummary) {
    const states = [
      `Python ${pyOk ? "Ready" : "Missing"}`,
      `g++ ${cppOk ? "Ready" : "Missing"}`,
      `Java ${javaOk ? "Ready" : "Missing"}`,
    ];
    elements.onboardingToolchainsSummary.textContent = states.join(" • ");
  }

  const folderCount = folderCountOverride !== null
    ? folderCountOverride
    : Number((data && data.linked_practice_count) || 0);
  const needsSetup = !data || !cppOk || !pyOk || !javaOk || folderCount === 0;
  elements.practiceOnboardingCard.style.display = (needsSetup && !dismissed) ? "block" : "none";
}

function renderToolchainsModal(data) {
  const container = elements.toolchainModalBody;
  container.innerHTML = "";

  const items = [
    { label: "C++ Compiler (g++)", key: "cpp" },
    { label: "Python Interpreter", key: "python" },
    { label: "Java Compiler (javac)", key: "java" },
    { label: "Java Runtime (java)", key: "java_runtime" },
  ];

  items.forEach((item) => {
    const info = data.compilers[item.key] || { available: false, version: "Not found", path: "" };
    const row = document.createElement("div");
    row.className = "toolchain-item";
    row.innerHTML = `
      <div class="toolchain-left">
        <span class="toolchain-name">${escapeHtml(item.label)}</span>
        <span class="toolchain-version">${escapeHtml(info.version || info.path || "Binary not in PATH")}</span>
      </div>
      <span class="toolchain-badge ${info.available ? "badge-ready" : "badge-missing"}">
        ${info.available ? "READY" : "MISSING"}
      </span>
    `;
    container.appendChild(row);
  });
}

async function loadContestsList(preferredContestId = null) {
  try {
    const res = await fetch("/api/contests");
    if (!res.ok) throw new Error("Failed to load contests list");
    const contests = await res.json();
    state.contests = contests;

    elements.contestSelect.innerHTML = "";
    if (contests.length === 0) {
      elements.contestSelect.innerHTML = "<option value=''>No contests found</option>";
      return;
    }

    const regularContests = contests.filter((c) => !c.is_practice);
    const practiceSheets = contests.filter((c) => c.is_practice);

    if (regularContests.length > 0) {
      const groupContests = document.createElement("optgroup");
      groupContests.label = "Contests & Mock Quiz";
      regularContests.forEach((c) => {
        const opt = document.createElement("option");
        opt.value = c.contest_id;
        opt.textContent = c.title;
        groupContests.appendChild(opt);
      });
      elements.contestSelect.appendChild(groupContests);
    }

    if (practiceSheets.length > 0) {
      // Group sheets by linked root folder label cleanly
      const byRoot = new Map();
      practiceSheets.forEach((s) => {
        const root = s.practice_root || "CP Practice";
        if (!byRoot.has(root)) byRoot.set(root, []);
        byRoot.get(root).push(s);
      });
      byRoot.forEach((sheets, rootPath) => {
        const groupPractice = document.createElement("optgroup");
        const folderName = rootPath.split(/[\\/]/).filter(Boolean).pop() || rootPath;
        groupPractice.label = `CP Practice — ${folderName}`;
        sheets.forEach((s) => {
          const opt = document.createElement("option");
          opt.value = s.contest_id;
          opt.textContent = s.title;
          groupPractice.appendChild(opt);
        });
        elements.contestSelect.appendChild(groupPractice);
      });
    }

    const validIds = new Set(contests.map((c) => c.contest_id));
    const chosenId = (preferredContestId && validIds.has(preferredContestId))
      ? preferredContestId
      : ((state.activeContestId && validIds.has(state.activeContestId)) ? state.activeContestId : contests[0].contest_id);

    hydrateChecklistFromExistingProgress();
    await selectContest(chosenId, state._pendingInitialProblemId || null);
    state._pendingInitialProblemId = null;
    updateContestChecklistUI();
    updateLandingHeroStats();
  } catch (err) {
    elements.contestSelect.innerHTML = "<option value=''>Error loading contests</option>";
  }
}

async function selectContest(contestId, initialProblemId = null) {
  try {
    if (state.activeContestId && state.activeContestId !== contestId && state.timer.isRunning) {
      pauseTimer();
    }

    const res = await fetch(`/api/contests/${contestId}`);
    if (!res.ok) throw new Error("Contest not found");
    const contestMeta = await res.json();

    state.activeContestId = contestId;
    state.contestMeta = contestMeta;
    elements.contestSelect.value = contestId;

    loadProblemStatuses();
    syncContestSolvedFromStatuses();
    renderProblemTabs(contestMeta.problems);
    updateContestChecklistUI();

    if (contestMeta.problems.length > 0) {
      const match = initialProblemId && contestMeta.problems.find((p) => p.problem_id === initialProblemId);
      await selectProblem(match ? match.problem_id : contestMeta.problems[0].problem_id);
    } else {
      updateTimerDisplay();
    }
  } catch (err) {
    console.error("Failed to select contest:", err);
  }
}

function renderProblemTabs(problems) {
  if (!elements.problemSelect) return;
  elements.problemSelect.innerHTML = "";

  problems.forEach((prob) => {
    const statusData = state.problemStatuses[prob.problem_id];
    const isChecked = isProblemCheckedInChecklist(state.activeContestId, prob.problem_id);
    const opt = document.createElement("option");
    opt.value = prob.problem_id;
    const prefix = isChecked ? "✓ " : "";
    const suffix = statusData && statusData.verdict ? ` [${statusData.verdict}]` : "";
    opt.textContent = `${prefix}${prob.short_name} · ${prob.name}${suffix}`;
    elements.problemSelect.appendChild(opt);
  });

  if (state.activeProblemId) {
    elements.problemSelect.value = state.activeProblemId;
  }

  // Update active problem status dot
  if (elements.activeProblemDot) {
    const stat = state.activeProblemId ? state.problemStatuses[state.activeProblemId] : null;
    const isChecked = isProblemCheckedInChecklist(state.activeContestId, state.activeProblemId);
    if (isChecked || (stat && stat.verdict === "AC")) {
      elements.activeProblemDot.className = "problem-status-dot active-dot dot-solved";
    } else if (stat && stat.verdict) {
      elements.activeProblemDot.className = "problem-status-dot active-dot dot-attempted";
    } else {
      elements.activeProblemDot.className = "problem-status-dot active-dot";
    }
  }

  // Update Prev / Next question navigation state
  const activeIdx = problems.findIndex((p) => p.problem_id === state.activeProblemId);
  if (elements.btnPrevProblem) {
    const hasPrev = activeIdx > 0;
    elements.btnPrevProblem.disabled = !hasPrev;
    elements.btnPrevProblem.title = hasPrev
      ? `Previous: ${problems[activeIdx - 1].short_name} · ${problems[activeIdx - 1].name}`
      : "No previous question";
  }
  if (elements.btnNextProblem) {
    const hasNext = activeIdx >= 0 && activeIdx < problems.length - 1;
    elements.btnNextProblem.disabled = !hasNext;
    elements.btnNextProblem.title = hasNext
      ? `Next: ${problems[activeIdx + 1].short_name} · ${problems[activeIdx + 1].name}`
      : "Last question in contest";
  }

  renderNavSidebar();
}

async function navigateProblem(delta) {
  if (!state.contestMeta || !state.contestMeta.problems) return;
  const problems = state.contestMeta.problems;
  const idx = problems.findIndex((p) => p.problem_id === state.activeProblemId);
  if (idx < 0) return;
  const nextIdx = idx + delta;
  if (nextIdx >= 0 && nextIdx < problems.length) {
    await selectProblem(problems[nextIdx].problem_id);
  }
}

async function selectProblem(problemId) {
  if (!state.contestMeta) return;

  const problem = state.contestMeta.problems.find((p) => p.problem_id === problemId);
  if (!problem) return;

  state.activeProblemId = problemId;
  state.activeProblem = problem;
  state.activeRefPath = null;
  state.isReferenceMode = false;

  // Update active tab style & status pill
  renderProblemTabs(state.contestMeta.problems);
  updateProblemStatusPill();

  // Render Statement (Unified Dark Markdown by default, optional PDF toggle) and Mockup Origin Header
  state.statementFormat = "auto";
  if (elements.btnOpenImporter) {
    elements.btnOpenImporter.style.display = (problem && problem.is_practice) ? "inline-flex" : "none";
  }
  if (elements.btnCopySubmitExt) {
    const extSubmit = problem && (problem.cf_submit_url || problem.external_url);
    elements.btnCopySubmitExt.style.display = extSubmit ? "inline-flex" : "none";
  }
  if (elements.lcPracticeSubmitBar) {
    elements.lcPracticeSubmitBar.style.display = "none";
  }
  if (elements.practiceSubmitMsg) {
    elements.practiceSubmitMsg.style.display = "none";
    elements.practiceSubmitMsg.textContent = "";
  }
  updateDescriptionOriginHeader(problem);
  updateStatementViewer();

  // For linked practice problems, auto-select the language of the original source file (cpp / python / java)
  if (problem.is_practice && problem.default_lang) {
    const prefLang = normalizeSupportedLang(problem.default_lang);
    state.activeLang = prefLang;
    if (elements.langSelect) elements.langSelect.value = prefLang;
  }
  updateRestoreOriginalButton();

  // Populate reference submissions selector
  populateReferenceSelector(problem.reference_submissions);
  populateStressRefSelector(problem.reference_submissions);
  loadProblemGeneratorConfig(state.activeContestId, problemId);
  loadCustomSnippets();

  // Load sample tests & custom tests for this problem
  state.sampleTests = [];
  state.activeSampleName = null;
  state.sampleDirty = false;
  loadSampleTestsList();
  loadCustomTestsList();

  // Reset judge cards and results
  clearJudgeView();

  // Default Left Panel to Problem Description when switching problems, sync solution state & refresh Submissions count
  state.activeSubmissionId = null;
  state.solutionViewLang = normalizeSupportedLang(state.activeLang);
  state.solutionSelectedVariant = { python: 0, java: 0, cpp: 0 };
  setLeftTab("description");
  applyContestModeVisibility();
  updateLeftSubmissionsBadge();
  updateTimerDisplay();

  // Update custom compare mode dropdown & load per-problem custom checker status
  state.activeCheckerConfig = null;
  syncCompareModeControl();
  loadProblemCheckerConfig(state.activeContestId, problemId);

  // Load code from disk & hydrate backend submission history / saved AC snapshots
  state.isDirty = false;
  scheduleUserStateSave(800);
  await Promise.all([
    loadActiveCode(true),
    loadProblemHistoryFromServer(state.activeContestId, state.activeProblemId),
  ]);
}

function populateStressRefSelector(refSubs) {
  if (!elements.stressRefSelect) return;
  elements.stressRefSelect.innerHTML = "";

  // 1. Auto-detect option
  const autoOpt = document.createElement("option");
  autoOpt.value = "";
  autoOpt.textContent = "Auto-detect Reference (Recommended)";
  elements.stressRefSelect.appendChild(autoOpt);

  // 2. Custom workspace solvers group
  const wsGroup = document.createElement("optgroup");
  wsGroup.label = "Custom Workspace Solvers";
  const brutePy = document.createElement("option");
  brutePy.value = "brute.py";
  brutePy.textContent = "workspace/brute.py";
  wsGroup.appendChild(brutePy);
  const bruteJava = document.createElement("option");
  bruteJava.value = "Brute.java";
  bruteJava.textContent = "workspace/Brute.java";
  wsGroup.appendChild(bruteJava);
  elements.stressRefSelect.appendChild(wsGroup);

  // 3. Official submissions from contest
  if (refSubs) {
    const categories = [
      { key: "accepted", label: "Accepted (Reference)" },
      { key: "wrong_answer", label: "Wrong Answer" },
      { key: "time_limit_exceeded", label: "Time Limit Exceeded" },
    ];
    categories.forEach((cat) => {
      const files = refSubs[cat.key];
      if (files && files.length > 0) {
        const optGroup = document.createElement("optgroup");
        optGroup.label = cat.label;
        files.forEach((filename) => {
          const opt = document.createElement("option");
          opt.value = `submissions/${cat.key}/${filename}`;
          opt.textContent = `${cat.label} / ${filename}`;
          optGroup.appendChild(opt);
        });
        elements.stressRefSelect.appendChild(optGroup);
      }
    });
  }
}

function populateReferenceSelector(refSubs) {
  if (!elements.refSubmissionSelect) return;
  const prevValue = elements.refSubmissionSelect.value;
  elements.refSubmissionSelect.innerHTML = '<option value="">My Workspace</option>';

  if (!refSubs || Object.keys(refSubs).length === 0) return;

  const isContest = state.timer.mode === "contest";
  const categories = isContest
    ? [
        { key: "wrong_answer", label: "Wrong Answer" },
        { key: "time_limit_exceeded", label: "Time Limit Exceeded" },
      ]
    : [
        { key: "accepted", label: "Accepted" },
        { key: "wrong_answer", label: "Wrong Answer" },
        { key: "time_limit_exceeded", label: "Time Limit Exceeded" },
      ];

  categories.forEach((cat) => {
    const files = refSubs[cat.key];
    if (files && files.length > 0) {
      const optGroup = document.createElement("optgroup");
      optGroup.label = cat.label;
      files.forEach((filename) => {
        const opt = document.createElement("option");
        opt.value = `${cat.key}/${filename}`;
        opt.textContent = `${cat.label} / ${filename}`;
        optGroup.appendChild(opt);
      });
      elements.refSubmissionSelect.appendChild(optGroup);
    }
  });

  if (prevValue && (!isContest || !prevValue.startsWith("accepted/"))) {
    elements.refSubmissionSelect.value = prevValue;
  }
}

function formatBreadcrumbPath(fullPath) {
  if (!fullPath) return ".../workspace/solution.py";
  const norm = fullPath.replace(/\\/g, "/");
  const parts = norm.split("/").filter(Boolean);
  if (parts.length <= 2) return norm;
  return `.../${parts.slice(-2).join("/")}`;
}

async function loadActiveCode(force = false) {
  if (!state.activeContestId || !state.activeProblemId) return;

  if (state.isDirty && !force) {
    // Do not overwrite user unsaved work unless forced
    return;
  }

  const reqSeq = (state._loadCodeSeq = (state._loadCodeSeq || 0) + 1);
  const reqContestId = state.activeContestId;
  const reqProblemId = state.activeProblemId;
  const reqLang = state.activeLang;
  const reqRefPath = state.activeRefPath;

  try {
    let url = `/api/problems/${reqContestId}/${reqProblemId}/code?lang=${reqLang}`;
    if (reqRefPath) {
      url += `&ref_path=${encodeURIComponent(reqRefPath)}`;
    }

    const res = await fetch(url);
    if (!res.ok) throw new Error(`Failed to load code (HTTP ${res.status})`);
    const data = await res.json();

    // Discard stale response if user switched problems or languages mid-request
    if (
      reqSeq !== state._loadCodeSeq ||
      state.activeContestId !== reqContestId ||
      state.activeProblemId !== reqProblemId
    ) {
      return;
    }

    setEditorCode(data.code, data.lang);
    if (elements.langSelect) {
      elements.langSelect.value = data.lang;
    }
    state.lastModified = data.last_modified;
    state.isReferenceMode = data.is_reference;

    elements.filePathDisplay.textContent = formatBreadcrumbPath(data.file_path);
    elements.filePathDisplay.dataset.fullPath = data.file_path;
    elements.filePathDisplay.title = data.file_path;

    // Toggle reference banner
    if (data.is_reference) {
      elements.refBanner.style.display = "flex";
      if (state.monacoEditor) {
        state.monacoEditor.updateOptions({ readOnly: true });
      } else {
        elements.editorFallback.readOnly = true;
      }
    } else {
      elements.refBanner.style.display = "none";
      if (state.monacoEditor) {
        state.monacoEditor.updateOptions({ readOnly: false });
      } else {
        elements.editorFallback.readOnly = false;
      }
    }

    refreshIcons();
  } catch (err) {
    console.error("Failed to load active code:", err);
  }
}

async function saveCodeToDisk() {
  if (!state.activeContestId || !state.activeProblemId) return;
  if (state.isReferenceMode) return;

  const currentCode = getEditorCode();
  try {
    const res = await fetch(`/api/problems/${state.activeContestId}/${state.activeProblemId}/code`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ lang: state.activeLang, code: currentCode }),
    });

    if (!res.ok) throw new Error("Failed to save code");
    const data = await res.json();
    state.lastModified = data.last_modified;
    setDirty(false);
  } catch (err) {
    alert(`Failed to save code: ${err.message}`);
  }
}

// =====================================================================
// Real-Time SSE Judging
// =====================================================================

async function startJudging(suite) {
  if (state.isJudging) return;
  if (!state.activeContestId || !state.activeProblemId) return;

  // Auto-expand console when starting judge
  toggleConsole(true);

  // Switch to Test Verdicts view
  setConsoleView("verdicts");

  // Auto-save any edited sample testcase before running sample suite
  if (suite === "sample" && state.sampleDirty && state.activeSampleName) {
    await saveActiveSampleTest({ silent: true });
  }

  // Auto-save code first if in workspace mode
  if (!state.isReferenceMode && state.isDirty) {
    await saveCodeToDisk();
  }

  state.isJudging = true;
  state.testResults = [];
  state.lastJudgeSuite = suite;
  state.lastCompileError = "";
  clearJudgeView();

  const runContestId = state.activeContestId;
  const runProblemId = state.activeProblemId;
  const runLang = state.activeLang;
  const runCodeSnapshot = getEditorCode();
  const runIsRef = Boolean(state.activeRefPath);
  const runKind = suite === "all" ? "Submission" : (suite === "custom" ? "My Tests" : "Samples");

  if (suite === "all" && state.timer.mode === "contest" && !state.timer.isRunning && runContestId) {
    const activeCTimer = ensureContestTimer(runContestId);
    if (activeCTimer && !activeCTimer.ended && !activeCTimer.completed && activeCTimer.countdownRemainingSec > 0) {
      startTimer();
    }
  }

  elements.btnRunSamples.style.display = "none";
  elements.btnJudgeAll.style.display = "none";
  elements.btnStopJudge.style.display = "inline-flex";
  if (elements.btnTopRun) elements.btnTopRun.style.display = "none";
  if (elements.btnTopSubmit) elements.btnTopSubmit.style.display = "none";
  if (elements.btnTopStop) elements.btnTopStop.style.display = "inline-flex";

  elements.progressBar.style.display = "block";
  elements.progressStageText.textContent = "Compiling solution...";
  elements.progressCountText.textContent = "0 / 0";
  elements.progressFill.style.width = "0%";

  const failFast = elements.chkFailFast ? elements.chkFailFast.checked : false;
  const abortCtrl = new AbortController();
  state.activeJudgeController = abortCtrl;

  const dispatchSseEvent = (eventName, rawData) => {
    if (!rawData) return;
    if (eventName === "status") {
      const data = JSON.parse(rawData);
      elements.progressStageText.textContent = data.message || "Compiling...";
    } else if (eventName === "compile_error") {
      const data = JSON.parse(rawData);
      state.lastCompileError = data.error || "";
      elements.progressStageText.textContent = "Compilation Error";
      renderCompileErrorResult(data.error);
      if (suite !== "sample") {
        const recorded = recordRunHistory({
          contestId: runContestId,
          problemId: runProblemId,
          kind: runKind,
          suite,
          lang: runLang,
          verdict: "CE",
          passed: 0,
          total: 0,
          compileError: data.error,
          code: runCodeSnapshot,
          isReference: runIsRef,
        });
        if (suite === "all" && recorded) {
          openLeftSubmissions(recorded.id);
        }
      }
      stopJudging();
    } else if (eventName === "compile_success") {
      const data = JSON.parse(rawData);
      state.judgeTotalTests = data.total_tests;
      elements.progressStageText.textContent = `Running tests (0 / ${data.total_tests})...`;
      elements.progressCountText.textContent = `0 / ${data.total_tests}`;
    } else if (eventName === "test_start") {
      const data = JSON.parse(rawData);
      elements.progressStageText.textContent = `Running test ${data.index} of ${data.total}: ${data.test_name}`;
      elements.progressCountText.textContent = `${data.index} / ${data.total}`;
      if (data.total > 0) {
        elements.progressFill.style.width = `${Math.round(((data.index - 1) / data.total) * 100)}%`;
      }
    } else if (eventName === "test_result") {
      const tcResult = JSON.parse(rawData);
      state.testResults.push(tcResult);
      updateFilterCounts();

      const currentCount = state.testResults.length;
      if (state.judgeTotalTests > 0) {
        elements.progressCountText.textContent = `${currentCount} / ${state.judgeTotalTests}`;
        elements.progressFill.style.width = `${Math.round((currentCount / state.judgeTotalTests) * 100)}%`;
      }
    } else if (eventName === "summary") {
      const summary = JSON.parse(rawData);
      const executedSuite = summary.suite || suite;
      elements.progressFill.style.width = "100%";
      elements.progressStageText.textContent = `Completed — ${summary.passed} of ${summary.total} Passed`;
      renderLeetCodeResult(summary);
      if (executedSuite !== "sample") {
        if (executedSuite === "all") {
          if (summary.overall_verdict === "AC") {
            markProblemSolvedInTimer(runContestId, runProblemId);
          } else {
            recordWrongAttemptInTimer(runContestId, runProblemId, summary.overall_verdict);
          }
        }
        const recorded = recordRunHistory({
          contestId: runContestId,
          problemId: runProblemId,
          kind: runKind,
          suite: executedSuite,
          lang: summary.lang || runLang,
          verdict: summary.overall_verdict,
          passed: summary.passed,
          total: summary.total,
          maxTimeMs: summary.max_time_ms,
          maxMemoryMb: summary.max_memory_mb,
          results: state.testResults.slice(),
          code: runCodeSnapshot,
          isReference: runIsRef,
        });
        if (executedSuite === "all" && recorded && !(state.activeProblem && state.activeProblem.is_practice)) {
          openLeftSubmissions(recorded.id);
        }
      }
      stopJudging();
    }
  };

  try {
    const res = await fetch("/api/judge/run-stream", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        contest_id: runContestId,
        problem_id: runProblemId,
        lang: runLang,
        suite,
        fail_fast: failFast,
        ref_submission: state.activeRefPath || null,
        compare_mode: getActiveCompareMode(),
      }),
      signal: abortCtrl.signal,
    });
    if (!res.ok || !res.body) {
      throw new Error(`HTTP ${res.status}`);
    }

    const reader = res.body.getReader();
    const decoder = new TextDecoder("utf-8");
    let buffer = "";

    const flushBlock = (block) => {
      const lines = block.split(/\r?\n/);
      let evName = "message";
      const dataLines = [];
      for (const ln of lines) {
        if (ln.startsWith("event:")) {
          evName = ln.slice(6).trim();
        } else if (ln.startsWith("data:")) {
          dataLines.push(ln.slice(5).trimStart());
        }
      }
      if (dataLines.length > 0) {
        dispatchSseEvent(evName, dataLines.join("\n"));
      }
    };

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const frames = buffer.split(/\r?\n\r?\n/);
      buffer = frames.pop() || "";
      for (const frame of frames) {
        if (frame.trim()) flushBlock(frame);
      }
    }
    buffer += decoder.decode();
    if (buffer.trim()) flushBlock(buffer);
    if (state.isJudging) stopJudging();
  } catch (err) {
    if (err && err.name === "AbortError") {
      stopJudging();
      return;
    }
    console.error("SSE connection error:", err);
    if (state.isJudging) {
      stopJudging();
      renderCompileErrorResult("Connection to local judge stream failed or was interrupted. Please click Submit / Run again.");
    } else {
      stopJudging();
    }
  }
}

function stopJudging() {
  if (state.activeJudgeController) {
    state.activeJudgeController.abort();
    state.activeJudgeController = null;
  }
  if (state.activeEventSource) {
    state.activeEventSource.close();
    state.activeEventSource = null;
  }
  state.isJudging = false;
  elements.btnRunSamples.style.display = "inline-flex";
  elements.btnJudgeAll.style.display = "inline-flex";
  elements.btnStopJudge.style.display = "none";
  if (elements.btnTopRun) elements.btnTopRun.style.display = "inline-flex";
  if (elements.btnTopSubmit) elements.btnTopSubmit.style.display = "inline-flex";
  if (elements.btnTopStop) elements.btnTopStop.style.display = "none";
  refreshIcons();
}

function clearJudgeView() {
  if (elements.judgeEmptyState) elements.judgeEmptyState.style.display = "flex";
  if (elements.leetcodeResultView) elements.leetcodeResultView.style.display = "none";
  if (elements.lcVerdictBannerCard) elements.lcVerdictBannerCard.style.display = "none";
  if (elements.lcBannerReviewStrip) elements.lcBannerReviewStrip.style.display = "none";
  if (elements.lcCompileErrorBox) elements.lcCompileErrorBox.style.display = "none";
  if (elements.progressBar) elements.progressBar.style.display = "none";
  if (elements.summaryBanner) elements.summaryBanner.style.display = "none";
  if (elements.testCardsList) elements.testCardsList.innerHTML = "";
  state.testResults = [];
  state.activeTestcase = null;
  if (elements.btnEditActiveSample) elements.btnEditActiveSample.style.display = "none";
  state.isAllTestsOpen = false;
  if (elements.lcAllTestsTable) elements.lcAllTestsTable.style.display = "none";
  if (elements.lcAllTestsChevron) elements.lcAllTestsChevron.style.transform = "rotate(0deg)";
}

function renderCompileErrorResult(errorText) {
  if (elements.judgeEmptyState) elements.judgeEmptyState.style.display = "none";
  if (elements.leetcodeResultView) elements.leetcodeResultView.style.display = "flex";
  if (elements.lcVerdictTitle) {
    elements.lcVerdictTitle.textContent = "Compile Error";
    elements.lcVerdictTitle.className = "lc-verdict-title verdict-ce";
  }
  if (elements.lcPassedCounter) elements.lcPassedCounter.textContent = "Build failed";
  if (elements.lcMetricsRow) elements.lcMetricsRow.style.display = "none";

  if (elements.lcCompileErrorBox) elements.lcCompileErrorBox.style.display = "flex";
  if (elements.lcCompileErrorText) elements.lcCompileErrorText.textContent = errorText;
  if (elements.lcTestcaseInspector) elements.lcTestcaseInspector.style.display = "none";

  // Mark wrong attempt in problem status
  if (state.activeProblemId) {
    const existing = state.problemStatuses[state.activeProblemId];
    if (!existing || existing.verdict !== "AC") {
      state.problemStatuses[state.activeProblemId] = { verdict: "CE", timestamp: Date.now() };
    }
    saveProblemStatuses();
    if (state.contestMeta && state.contestMeta.problems) {
      renderProblemTabs(state.contestMeta.problems);
    }
    updateProblemStatusPill();
  }

  // Visual verdict banner
  if (elements.lcVerdictBannerCard) {
    elements.lcVerdictBannerCard.style.display = "flex";
    elements.lcVerdictBannerCard.className = "lc-verdict-banner-card banner-failed";
    if (elements.lcBannerIcon) elements.lcBannerIcon.setAttribute("data-lucide", "alert-triangle");
    if (elements.lcBannerTitle) elements.lcBannerTitle.textContent = "Compile Error (Wrong Attempt)";
    if (elements.lcBannerSubtitle) {
      elements.lcBannerSubtitle.textContent = "Build failed. Inspect compiler diagnostics below.";
    }
  }

  updatePracticeSubmitBarVisibility();
  refreshIcons();
}

function updatePracticeSubmitBarVisibility() {
  if (!elements.lcPracticeSubmitBar) return;
  const prob = state.activeProblem;
  const isPractice = Boolean(prob && prob.is_practice);
  elements.lcPracticeSubmitBar.style.display = isPractice ? "flex" : "none";
  if (isPractice) {
    if (elements.btnSubmitExternal) {
      const submitUrl = prob.cf_submit_url || prob.external_url || "";
      elements.btnSubmitExternal.style.display = submitUrl ? "inline-flex" : "none";
    }
    if (elements.btnVerifyCfVerdict) {
      const isCf = prob.platform === "codeforces" || Boolean(prob.cf_contest_id);
      elements.btnVerifyCfVerdict.style.display = isCf ? "inline-flex" : "none";
    }
    if (elements.btnStressVsOriginal) {
      const hasOrig = Boolean(prob.source_file_map && Object.keys(prob.source_file_map).length > 0);
      elements.btnStressVsOriginal.style.display = hasOrig ? "inline-flex" : "none";
    }
  }
}

function renderLeetCodeResult(summary) {
  if (elements.judgeEmptyState) elements.judgeEmptyState.style.display = "none";
  if (elements.leetcodeResultView) elements.leetcodeResultView.style.display = "flex";
  if (elements.lcCompileErrorBox) elements.lcCompileErrorBox.style.display = "none";
  if (elements.lcTestcaseInspector) elements.lcTestcaseInspector.style.display = "flex";
  if (elements.lcMetricsRow) elements.lcMetricsRow.style.display = "flex";

  const failedTests = state.testResults.filter((t) => t.verdict !== "AC");
  const failedCount = failedTests.length;

  let verdictTitle = "Accepted";
  if (summary.overall_verdict === "WA") verdictTitle = "Wrong Answer";
  else if (summary.overall_verdict === "TLE") verdictTitle = "Time Limit Exceeded";
  else if (summary.overall_verdict === "MLE") verdictTitle = "Memory Limit Exceeded";
  else if (summary.overall_verdict === "RE") verdictTitle = "Runtime Error";
  else if (summary.overall_verdict === "CE") verdictTitle = "Compile Error";

  if (elements.lcVerdictTitle) {
    elements.lcVerdictTitle.textContent = verdictTitle;
    elements.lcVerdictTitle.className = `lc-verdict-title ${getVerdictClass(summary.overall_verdict)}`;
  }
  if (elements.lcPassedCounter) {
    elements.lcPassedCounter.textContent = `${summary.passed} / ${summary.total} testcases passed`;
  }
  if (elements.lcRuntimeVal) {
    elements.lcRuntimeVal.textContent = `${Number(summary.max_time_ms || 0).toFixed(1)} ms`;
  }
  if (elements.lcMemoryVal) {
    elements.lcMemoryVal.textContent = `${Number(summary.max_memory_mb || 0).toFixed(1)} MB`;
  }

  // Update problem solved / wrong attempt status (only Submit / suite='all' with >=1 test marks AC)
  let contestCompletionInfo = null;
  const hasAnyTests = Number(summary.total || 0) > 0;
  if (state.activeProblemId && hasAnyTests) {
    const isSubmissionRun = (summary.suite || state.lastJudgeSuite) === "all";
    if (summary.overall_verdict === "AC" && isSubmissionRun) {
      state.problemStatuses[state.activeProblemId] = { verdict: "AC", timestamp: Date.now() };
      contestCompletionInfo = setProblemChecklistState(state.activeContestId, state.activeProblemId, true, "ac");
      ensureReviewEnrolledOnAc(state.activeContestId, state.activeProblemId);
    } else if (summary.overall_verdict !== "AC") {
      const existing = state.problemStatuses[state.activeProblemId];
      if (!existing || existing.verdict !== "AC") {
        state.problemStatuses[state.activeProblemId] = { verdict: summary.overall_verdict, timestamp: Date.now() };
      }
    }
    if (elements.lcBannerReviewStrip) {
      const revKey = getReviewKey(state.activeContestId, state.activeProblemId);
      const revEntry = state.reviews ? state.reviews[revKey] : null;
      if (summary.overall_verdict === "AC" || revEntry) {
        elements.lcBannerReviewStrip.style.display = "flex";
        if (elements.lcBannerReviewLabel) {
          elements.lcBannerReviewLabel.textContent = revEntry
            ? `Next Review (${revEntry.interval_days}d):`
            : "Schedule Review:";
        }
      } else {
        elements.lcBannerReviewStrip.style.display = "none";
      }
    }
    saveProblemStatuses();
    if (state.contestMeta && state.contestMeta.problems) {
      renderProblemTabs(state.contestMeta.problems);
    }
    updateProblemStatusPill();
  }

  // Prominent visual banner card
  if (elements.lcVerdictBannerCard) {
    elements.lcVerdictBannerCard.style.display = "flex";
    if (!hasAnyTests) {
      elements.lcVerdictBannerCard.className = "lc-verdict-banner-card banner-failed";
      if (elements.lcBannerIcon) elements.lcBannerIcon.setAttribute("data-lucide", "alert-triangle");
      if (elements.lcBannerTitle) elements.lcBannerTitle.textContent = "No Test Cases Found (0 Tests Executed)";
      if (elements.lcBannerSubtitle) {
        elements.lcBannerSubtitle.textContent = "This problem has no .cph sample tests yet. Add a Custom Test or open Sample Cases.";
      }
      if (elements.btnBannerChecklist) elements.btnBannerChecklist.style.display = "none";
    } else if (summary.overall_verdict === "AC") {
      const isContestComplete = Boolean(
        (summary.suite || state.lastJudgeSuite) === "all" &&
        contestCompletionInfo &&
        contestCompletionInfo.stats &&
        contestCompletionInfo.stats.isCompleted
      );
      elements.lcVerdictBannerCard.className = "lc-verdict-banner-card banner-solved";
      if (elements.lcBannerIcon) elements.lcBannerIcon.setAttribute("data-lucide", "check-circle-2");
      if (elements.lcBannerTitle) {
        elements.lcBannerTitle.textContent = isContestComplete
          ? `Contest Complete! (${contestCompletionInfo.stats.checked}/${contestCompletionInfo.stats.total} Solved)`
          : "Problem Solved! (Accepted)";
      }
      if (elements.lcBannerSubtitle) {
        const cTitle = state.contestMeta ? state.contestMeta.title : "this contest";
        elements.lcBannerSubtitle.textContent = isContestComplete
          ? `All ${contestCompletionInfo.stats.total} questions in ${cTitle} completed and checked off!`
          : `All ${summary.total} testcase(s) passed successfully in ${Number(summary.max_time_ms || 0).toFixed(1)} ms.`;
      }
      if (elements.btnBannerChecklist) {
        const showBtn = (summary.suite || state.lastJudgeSuite) === "all";
        elements.btnBannerChecklist.style.display = showBtn ? "inline-flex" : "none";
        const spanEl = elements.btnBannerChecklist.querySelector("span");
        if (spanEl && contestCompletionInfo && contestCompletionInfo.stats) {
          spanEl.textContent = isContestComplete
            ? `Checklist (${contestCompletionInfo.stats.checked}/${contestCompletionInfo.stats.total} ✓)`
            : `Checklist (${contestCompletionInfo.stats.checked}/${contestCompletionInfo.stats.total})`;
        }
      }
    } else {
      elements.lcVerdictBannerCard.className = "lc-verdict-banner-card banner-failed";
      if (elements.lcBannerIcon) elements.lcBannerIcon.setAttribute("data-lucide", "alert-circle");
      if (elements.lcBannerTitle) elements.lcBannerTitle.textContent = `${verdictTitle} (Wrong Attempt)`;
      if (elements.lcBannerSubtitle) {
        elements.lcBannerSubtitle.textContent = `${failedCount} of ${summary.total} testcase(s) failed. Inspect the mismatched output below.`;
      }
      if (elements.btnBannerChecklist) {
        elements.btnBannerChecklist.style.display = "none";
      }
    }
  }

  // Practice Submit Follow-Up Bar (Copy & Submit Externally, Verify CF Handle Verdict, Stress vs Original)
  updatePracticeSubmitBarVisibility();

  // Display only wrong/failed cases on failure, or sample cases on success
  let displayCases = [];
  if (failedCount > 0) {
    if (elements.lcTabsLabel) {
      elements.lcTabsLabel.textContent = failedCount === 1 ? "Failed Testcase:" : "Failed Testcases:";
    }
    displayCases = failedTests;
  } else {
    if (elements.lcTabsLabel) {
      elements.lcTabsLabel.textContent = "Sample Testcases:";
    }
    displayCases = state.testResults.filter((t) => t.suite === "sample");
    if (displayCases.length === 0) displayCases = state.testResults.slice(0, 3);
  }

  if (elements.lcCasePills) {
    elements.lcCasePills.innerHTML = "";
    displayCases.forEach((tc, idx) => {
      const pill = document.createElement("button");
      const isFail = tc.verdict !== "AC";
      pill.className = `lc-case-pill ${isFail ? "failed" : "passed"} ${idx === 0 ? "active" : ""}`;
      pill.innerHTML = `<span>${escapeHtml(tc.test_name)}</span>${isFail ? `<span>(${escapeHtml(tc.verdict)})</span>` : ""}`;
      pill.addEventListener("click", () => {
        elements.lcCasePills.querySelectorAll(".lc-case-pill").forEach((p) => p.classList.remove("active"));
        pill.classList.add("active");
        selectTestcaseDetail(tc);
      });
      elements.lcCasePills.appendChild(pill);
    });
  }

  // Select the first case (which is the first failed case on failure!)
  if (displayCases.length > 0) {
    selectTestcaseDetail(displayCases[0]);
  }

  // Populate secondary table with all tests (hidden by default)
  renderAllTestsTable();
  refreshIcons();
}

function selectTestcaseDetail(tc) {
  if (!tc) return;
  state.activeTestcase = tc;

  // Edit option strictly restricted to canonical sample testcases (never secret or custom)
  if (elements.btnEditActiveSample) {
    elements.btnEditActiveSample.style.display = tc.suite === "sample" ? "inline-flex" : "none";
  }

  if (elements.lcInputContent) {
    elements.lcInputContent.textContent = tc.input_preview || "(empty stdin)";
  }

  const isFailed = tc.verdict !== "AC";
  if (elements.lcActualLabel) {
    elements.lcActualLabel.textContent = isFailed ? `Output (${tc.verdict})` : "Output";
  }
  if (elements.lcActualContent) {
    elements.lcActualContent.textContent = tc.actual_preview || "(empty stdout)";
  }

  if (elements.lcExpectedGroup && elements.lcExpectedContent) {
    if (tc.expected_preview !== undefined && tc.expected_preview !== null) {
      elements.lcExpectedGroup.style.display = "flex";
      elements.lcExpectedContent.textContent = tc.expected_preview || "(empty expected)";
    } else {
      elements.lcExpectedGroup.style.display = "none";
    }
  }

  if (elements.lcDiagGroup && elements.lcDiagContent) {
    if (tc.stderr_preview || (isFailed && tc.diff_message)) {
      elements.lcDiagGroup.style.display = "flex";
      if (tc.stderr_preview) {
        if (elements.lcDiagLabel) elements.lcDiagLabel.textContent = "Standard Error (stderr)";
        elements.lcDiagContent.textContent = tc.stderr_preview;
        elements.lcDiagContent.className = "lc-diff-banner error-text";
      } else {
        if (elements.lcDiagLabel) elements.lcDiagLabel.textContent = "Difference Diagnostics";
        elements.lcDiagContent.textContent = tc.diff_message;
        elements.lcDiagContent.className = "lc-diff-banner";
      }
    } else {
      elements.lcDiagGroup.style.display = "none";
    }
  }

  renderInteractionTranscript(elements.lcTranscriptGroup, elements.lcTranscriptContent, tc.interaction_transcript);

  // Update Visual Side-by-Side Diff and Whitespace Inspector
  updateDiffViewer(tc.expected_preview || "", tc.actual_preview || "");
  detectWhitespaceDifferences(tc.actual_preview || "", tc.expected_preview || "");

  refreshIcons();
}

// =====================================================================
// Visual Diff Inspector & Whitespace Detector
// =====================================================================

function setDiffViewMode(mode) {
  state.diffViewMode = mode;
  const isDiff = mode === "diff";

  if (elements.btnModeDiff) elements.btnModeDiff.classList.toggle("active", isDiff);
  if (elements.btnModeText) elements.btnModeText.classList.toggle("active", !isDiff);

  if (elements.lcDiffEditorWrapper) {
    elements.lcDiffEditorWrapper.style.display = isDiff ? "flex" : "none";
  }
  if (elements.lcActualGroup) {
    elements.lcActualGroup.style.display = isDiff ? "none" : "flex";
  }
  if (elements.lcExpectedGroup) {
    elements.lcExpectedGroup.style.display = isDiff ? "none" : "flex";
  }

  if (isDiff && state.monacoDiffEditor) {
    setTimeout(() => {
      state.monacoDiffEditor.layout();
    }, 50);
  }
}

function updateDiffViewer(expected, actual) {
  if (!state.monacoDiffEditor || !window.monaco) return;
  try {
    const originalModel = window.monaco.editor.createModel(expected || "", "text/plain");
    const modifiedModel = window.monaco.editor.createModel(actual || "", "text/plain");
    state.monacoDiffEditor.setModel({
      original: originalModel,
      modified: modifiedModel,
    });
  } catch (err) {
    console.warn("Failed to update Monaco diff model:", err);
  }
}

function detectWhitespaceDifferences(actual, expected) {
  if (!elements.lcWhitespaceBadges) return;
  elements.lcWhitespaceBadges.innerHTML = "";
  if (!actual || !expected) return;

  const badges = [];
  const actHasCrlf = actual.includes("\r\n");
  const expHasCrlf = expected.includes("\r\n");
  if (actHasCrlf !== expHasCrlf) {
    badges.push(`<span class="badge-ws badge-crlf">Line Endings: ${actHasCrlf ? "CRLF" : "LF"} vs ${expHasCrlf ? "CRLF" : "LF"}</span>`);
  }

  const hasActTrailing = /[ \t]+$/m.test(actual);
  const hasExpTrailing = /[ \t]+$/m.test(expected);
  if (hasActTrailing && !hasExpTrailing) {
    badges.push(`<span class="badge-ws badge-trailing">Trailing Whitespace Detected</span>`);
  }

  const actEofNewline = actual.endsWith("\n") || actual.endsWith("\r\n");
  const expEofNewline = expected.endsWith("\n") || expected.endsWith("\r\n");
  if (actEofNewline !== expEofNewline) {
    badges.push(`<span class="badge-ws badge-newline">EOF Trailing Newline Mismatch</span>`);
  }

  elements.lcWhitespaceBadges.innerHTML = badges.join("");
}

// =====================================================================
// Custom Persistent Test Cases Management
// =====================================================================

async function loadCustomTestsList() {
  if (!state.activeContestId || !state.activeProblemId || !elements.customTestsList) return;
  try {
    const res = await fetch(`/api/problems/${state.activeContestId}/${state.activeProblemId}/custom-tests`);
    if (!res.ok) return;
    const tests = await res.json();
    state.customTests = tests;

    if (elements.customTestsCount) {
      elements.customTestsCount.textContent = `${tests.length} saved`;
    }

    elements.customTestsList.innerHTML = "";
    if (tests.length === 0) {
      elements.customTestsList.innerHTML = '<div class="custom-tests-empty">No saved custom testcases yet. Click "Save to My Tests" to add one.</div>';
      return;
    }

    tests.forEach((tc) => {
      const item = document.createElement("div");
      item.className = "custom-test-item";
      item.innerHTML = `
        <div class="custom-test-info">
          <span class="custom-test-name">${escapeHtml(tc.name)}</span>
          <span class="custom-test-preview">${escapeHtml(tc.input_text.replace(/\\r?\\n/g, " ").slice(0, 60))}</span>
        </div>
        <div class="custom-test-actions">
          <button class="btn btn-xs btn-outline btn-load-tc" title="Load into custom stdin input">Load</button>
          <button class="btn btn-xs btn-outline btn-del-tc" title="Delete custom testcase">Delete</button>
        </div>
      `;

      item.querySelector(".btn-load-tc").addEventListener("click", () => {
        elements.customStdinInput.value = tc.input_text;
        // Switch tab to Custom Input view
        setConsoleView("custom");
      });

      item.querySelector(".btn-del-tc").addEventListener("click", async () => {
        await deleteCustomTest(tc.name);
      });

      elements.customTestsList.appendChild(item);
    });
  } catch (err) {
    console.error("Failed to load custom tests:", err);
  }
}

async function saveCustomTest(name, inputText, expectedText = "") {
  if (!state.activeContestId || !state.activeProblemId) return;
  try {
    const res = await fetch(`/api/problems/${state.activeContestId}/${state.activeProblemId}/custom-tests`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        name: name,
        input_text: inputText,
        expected_text: expectedText,
      }),
    });
    if (!res.ok) throw new Error("Failed to save custom testcase");
    await loadCustomTestsList();
  } catch (err) {
    alert(`Could not save custom test: ${err.message}`);
  }
}

async function deleteCustomTest(name) {
  if (!state.activeContestId || !state.activeProblemId) return;
  try {
    const res = await fetch(`/api/problems/${state.activeContestId}/${state.activeProblemId}/custom-tests/${encodeURIComponent(name)}`, {
      method: "DELETE",
    });
    if (!res.ok) throw new Error("Failed to delete custom testcase");
    await loadCustomTestsList();
  } catch (err) {
    alert(`Could not delete testcase: ${err.message}`);
  }
}

// =====================================================================
// Console View Switcher & Sample Test Cases Editor (Sample Suite Only)
// =====================================================================

function setConsoleView(targetView) {
  elements.viewTabs.forEach((t) => {
    const isSelected = t.dataset.view === targetView;
    t.classList.toggle("active", isSelected);
    t.setAttribute("aria-selected", isSelected ? "true" : "false");
  });
  if (elements.viewVerdicts) elements.viewVerdicts.classList.toggle("active", targetView === "verdicts");
  if (elements.viewSamples) elements.viewSamples.classList.toggle("active", targetView === "samples");
  if (elements.viewCustom) elements.viewCustom.classList.toggle("active", targetView === "custom");
  if (elements.viewStress) elements.viewStress.classList.toggle("active", targetView === "stress");
}

function setSampleSaveStatus(text, statusClass = "") {
  if (!elements.sampleSaveIndicator) return;
  elements.sampleSaveIndicator.textContent = text || "";
  elements.sampleSaveIndicator.className = statusClass
    ? `sample-save-status ${statusClass}`
    : "sample-save-status";
}

function getActiveSampleCase() {
  return state.sampleTests.find((s) => s.name === state.activeSampleName) || null;
}

function renderSampleEditor() {
  if (!elements.sampleEditorWrap || !elements.sampleEmptyState) return;
  const tests = state.sampleTests || [];
  const anyEdited = tests.some((t) => t.is_edited);

  if (elements.sampleEditedDot) {
    elements.sampleEditedDot.style.display = anyEdited ? "inline-block" : "none";
  }

  if (tests.length === 0) {
    elements.sampleEmptyState.style.display = "flex";
    elements.sampleEditorWrap.style.display = "none";
    return;
  }

  elements.sampleEmptyState.style.display = "none";
  elements.sampleEditorWrap.style.display = "flex";

  if (!state.activeSampleName || !tests.some((t) => t.name === state.activeSampleName)) {
    state.activeSampleName = tests[0].name;
  }

  if (elements.sampleCasePills) {
    elements.sampleCasePills.innerHTML = "";
    tests.forEach((tc, idx) => {
      const pill = document.createElement("button");
      pill.type = "button";
      const isActive = tc.name === state.activeSampleName;
      pill.className = `lc-case-pill${tc.is_edited ? " edited" : ""}${isActive ? " active" : ""}`;
      pill.textContent = `Sample ${idx + 1}`;
      pill.title = tc.test_name + (tc.is_edited ? " (Modified)" : "");
      pill.addEventListener("click", () => selectSampleCase(tc.name));
      elements.sampleCasePills.appendChild(pill);
    });
  }

  const active = getActiveSampleCase();
  if (!active) return;

  if (elements.sampleEditInput) {
    elements.sampleEditInput.value = active.input_text || "";
    elements.sampleEditInput.disabled = Boolean(active.is_truncated);
  }
  if (elements.sampleEditExpected) {
    elements.sampleEditExpected.value = active.expected_text || "";
    elements.sampleEditExpected.disabled = Boolean(active.is_truncated);
  }
  if (elements.btnSaveSample) {
    elements.btnSaveSample.disabled = Boolean(active.is_truncated);
  }
  if (elements.sampleEditedBadge) {
    elements.sampleEditedBadge.style.display = active.is_edited ? "inline-flex" : "none";
  }
  if (elements.btnResetSample) {
    elements.btnResetSample.style.display = active.is_edited ? "inline-flex" : "none";
  }
  if (elements.btnResetAllSamples) {
    elements.btnResetAllSamples.style.display = anyEdited ? "inline-flex" : "none";
  }
  if (elements.sampleDescNote) {
    if (active.description) {
      elements.sampleDescNote.style.display = "block";
      elements.sampleDescNote.textContent = active.description;
    } else {
      elements.sampleDescNote.style.display = "none";
      elements.sampleDescNote.textContent = "";
    }
  }
  if (elements.sampleTruncatedNote) {
    elements.sampleTruncatedNote.style.display = active.is_truncated ? "block" : "none";
  }

  if (!state.sampleDirty) {
    setSampleSaveStatus(active.is_edited ? "Modified" : "", "");
  }
}

async function loadSampleTestsList(preferredName = null) {
  if (!state.activeContestId || !state.activeProblemId) return;
  try {
    const res = await fetch(`/api/problems/${state.activeContestId}/${state.activeProblemId}/sample-tests`);
    if (!res.ok) return;
    const tests = await res.json();
    state.sampleTests = tests;
    if (preferredName && tests.some((t) => t.name === preferredName)) {
      state.activeSampleName = preferredName;
    } else if (!state.activeSampleName || !tests.some((t) => t.name === state.activeSampleName)) {
      state.activeSampleName = tests.length > 0 ? tests[0].name : null;
    }
    state.sampleDirty = false;
    renderSampleEditor();
  } catch (err) {
    console.error("Failed to load sample tests:", err);
  }
}

async function selectSampleCase(sampleName) {
  if (!sampleName) return;
  if (state.sampleDirty && state.activeSampleName && state.activeSampleName !== sampleName) {
    await saveActiveSampleTest({ silent: true });
  }
  state.activeSampleName = sampleName;
  state.sampleDirty = false;
  renderSampleEditor();
}

async function saveActiveSampleTest({ silent = false } = {}) {
  if (!state.activeContestId || !state.activeProblemId || !state.activeSampleName) return false;
  const active = getActiveSampleCase();
  if (!active || active.is_truncated) return false;

  const inputVal = elements.sampleEditInput ? elements.sampleEditInput.value : "";
  const expectedVal = elements.sampleEditExpected ? elements.sampleEditExpected.value : "";

  try {
    const res = await fetch(
      `/api/problems/${state.activeContestId}/${state.activeProblemId}/sample-tests/${encodeURIComponent(state.activeSampleName)}`,
      {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          input_text: inputVal,
          expected_text: expectedVal,
        }),
      }
    );
    if (!res.ok) {
      const errData = await res.json().catch(() => ({}));
      throw new Error(errData.detail || "Failed to save sample testcase");
    }
    const updated = await res.json();
    const idx = state.sampleTests.findIndex((t) => t.name === updated.name);
    if (idx >= 0) {
      state.sampleTests[idx] = updated;
    }
    state.sampleDirty = false;
    renderSampleEditor();
    setSampleSaveStatus("Saved", "saved");
    return true;
  } catch (err) {
    if (!silent) {
      alert(`Could not save sample testcase: ${err.message}`);
    }
    return false;
  }
}

async function resetSampleCase(sampleName) {
  if (!state.activeContestId || !state.activeProblemId || !sampleName) return;
  try {
    const res = await fetch(
      `/api/problems/${state.activeContestId}/${state.activeProblemId}/sample-tests/${encodeURIComponent(sampleName)}`,
      { method: "DELETE" }
    );
    if (!res.ok) throw new Error("Failed to reset sample testcase");
    const restored = await res.json();
    const idx = state.sampleTests.findIndex((t) => t.name === restored.name);
    if (idx >= 0) {
      state.sampleTests[idx] = restored;
    }
    state.sampleDirty = false;
    renderSampleEditor();
    setSampleSaveStatus("Reset to original", "saved");
  } catch (err) {
    alert(`Could not reset sample testcase: ${err.message}`);
  }
}

async function resetAllSampleCases() {
  if (!state.activeContestId || !state.activeProblemId) return;
  try {
    const res = await fetch(
      `/api/problems/${state.activeContestId}/${state.activeProblemId}/sample-tests`,
      { method: "DELETE" }
    );
    if (!res.ok) throw new Error("Failed to reset sample testcases");
    state.sampleTests = await res.json();
    state.sampleDirty = false;
    renderSampleEditor();
    setSampleSaveStatus("All reset to original", "saved");
  } catch (err) {
    alert(`Could not reset sample testcases: ${err.message}`);
  }
}

// =====================================================================
// Automated Differential Stress Testing
// =====================================================================

// =====================================================================
// Stress Tester & Custom Seeded Generator
// =====================================================================

let _lastStressSeed = null;

function renderInteractionTranscript(groupEl, contentEl, rawTranscript) {
  if (!groupEl || !contentEl) return;
  const rawTx = typeof rawTranscript === "string" ? rawTranscript.trim() : "";
  if (!rawTx) {
    groupEl.style.display = "none";
    contentEl.innerHTML = "";
    return;
  }
  groupEl.style.display = "flex";
  contentEl.innerHTML = "";
  rawTx.split("\n").forEach((line) => {
    if (line.startsWith("... [interaction transcript truncated]")) {
      const note = document.createElement("div");
      note.className = "transcript-trunc";
      note.textContent = line;
      contentEl.appendChild(note);
      return;
    }
    const row = document.createElement("div");
    row.className = "transcript-line";
    if (line.startsWith("[I->S] ")) {
      const badge = document.createElement("span");
      badge.className = "transcript-dir transcript-dir-int";
      badge.textContent = "I→S";
      const txt = document.createElement("span");
      txt.textContent = line.slice(7);
      row.append(badge, txt);
    } else if (line.startsWith("[S->I] ")) {
      const badge = document.createElement("span");
      badge.className = "transcript-dir transcript-dir-sol";
      badge.textContent = "S→I";
      const txt = document.createElement("span");
      txt.textContent = line.slice(7);
      row.append(badge, txt);
    } else {
      row.textContent = line;
    }
    contentEl.appendChild(row);
  });
}

function setStressGenStatus(msg, kind = "") {
  if (!elements.stressGenStatus) return;
  if (!msg) {
    elements.stressGenStatus.textContent = "";
    elements.stressGenStatus.className = "checker-modal-status";
    return;
  }
  elements.stressGenStatus.textContent = msg;
  elements.stressGenStatus.className = `checker-modal-status${kind ? " is-" + kind : ""}`;
}

function getGeneratorStarterCode(lang) {
  if (lang === "cpp") {
    return [
      "#include <bits/stdc++.h>",
      "using namespace std;",
      "",
      "// Seeded stress-test generator: argv[1] is a deterministic integer seed.",
      "int main(int argc, char** argv) {",
      "    unsigned long long seed = (argc > 1) ? stoull(argv[1]) : 1ULL;",
      "    mt19937_64 rng(seed);",
      "    auto rand_int = [&](long long l, long long r) {",
      "        return uniform_int_distribution<long long>(l, r)(rng);",
      "    };",
      "    int n = (int)rand_int(1, 10);",
      "    cout << n << '\\n';",
      "    for (int i = 0; i < n; ++i) {",
      "        cout << rand_int(1, 20) << (i + 1 == n ? '\\n' : ' ');",
      "    }",
      "    return 0;",
      "}",
    ].join("\n");
  }
  if (lang === "java") {
    return [
      "import java.util.*;",
      "",
      "public class Gen {",
      "    public static void main(String[] args) {",
      "        long seed = args.length > 0 ? Long.parseLong(args[0]) : 1L;",
      "        Random rng = new Random(seed);",
      "        int n = 1 + rng.nextInt(10);",
      "        System.out.println(n);",
      "        StringBuilder sb = new StringBuilder();",
      "        for (int i = 0; i < n; i++) {",
      "            if (i > 0) sb.append(' ');",
      "            sb.append(1 + rng.nextInt(20));",
      "        }",
      "        System.out.println(sb);",
      "    }",
      "}",
    ].join("\n");
  }
  return [
    "import random",
    "import sys",
    "",
    "# Seeded stress-test generator: sys.argv[1] is a deterministic integer seed.",
    "seed = int(sys.argv[1]) if len(sys.argv) > 1 else 1",
    "rng = random.Random(seed)",
    "n = rng.randint(1, 10)",
    "arr = [rng.randint(1, 20) for _ in range(n)]",
    "print(n)",
    "print(' '.join(map(str, arr)))",
  ].join("\n");
}

async function loadProblemGeneratorConfig(contestId, problemId, langOverride = null) {
  if (!contestId || !problemId) return;
  try {
    const qs = langOverride ? `?lang=${encodeURIComponent(langOverride)}` : "";
    const res = await fetch(
      `/api/problems/${encodeURIComponent(contestId)}/${encodeURIComponent(problemId)}/generator${qs}`
    );
    if (!res.ok) return;
    const data = await res.json();
    if (state.activeContestId !== contestId || state.activeProblemId !== problemId) return;
    if (elements.stressGenLang && !langOverride) elements.stressGenLang.value = data.lang || "python";
    if (elements.stressGenEnabled) elements.stressGenEnabled.checked = Boolean(data.enabled);
    if (elements.stressGenEditor) elements.stressGenEditor.value = data.code || "";
    if (elements.stressGenActiveBadge) {
      elements.stressGenActiveBadge.style.display = data.enabled ? "inline-flex" : "none";
    }
  } catch (e) {}
}

async function saveGeneratorConfig() {
  if (!state.activeContestId || !state.activeProblemId) return;
  const lang = (elements.stressGenLang && elements.stressGenLang.value) || "python";
  const enabled = Boolean(elements.stressGenEnabled && elements.stressGenEnabled.checked);
  const code = (elements.stressGenEditor && elements.stressGenEditor.value) || "";
  if (elements.btnSaveGenerator) elements.btnSaveGenerator.disabled = true;
  setStressGenStatus("Saving generator...");
  try {
    const res = await fetch(
      `/api/problems/${encodeURIComponent(state.activeContestId)}/${encodeURIComponent(state.activeProblemId)}/generator`,
      {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ lang, enabled, code }),
      }
    );
    const data = await res.json();
    if (!res.ok) {
      setStressGenStatus(data.detail || `Failed to save generator (HTTP ${res.status}).`, "error");
      return;
    }
    if (elements.stressGenActiveBadge) {
      elements.stressGenActiveBadge.style.display = data.enabled ? "inline-flex" : "none";
    }
    setStressGenStatus(
      data.enabled ? `Saved ${lang} generator and enabled for stress tests.` : `${lang} generator saved (disabled).`,
      "success"
    );
  } catch (err) {
    setStressGenStatus(`Failed to save generator: ${err.message}`, "error");
  } finally {
    if (elements.btnSaveGenerator) elements.btnSaveGenerator.disabled = false;
  }
}

async function runStressTest() {
  if (!state.activeContestId || !state.activeProblemId) return;

  const btn = elements.btnRunStress;
  const prevHtml = btn.innerHTML;
  btn.disabled = true;
  btn.innerHTML = '<span>Running...</span>';

  // Auto-save latest code from editor to disk before compiling
  try {
    await saveCodeToDisk();
  } catch (saveErr) {
    console.warn("Could not auto-save before stress testing:", saveErr);
  }

  elements.stressResultsBox.style.display = "flex";
  elements.stressStatusBadge.className = "verdict-badge verdict-empty";
  elements.stressStatusBadge.textContent = "Running";
  elements.stressStatusText.textContent = "Fuzzing testcases...";
  elements.stressCounterexampleDetails.style.display = "none";
  if (elements.stressMetaRow) elements.stressMetaRow.style.display = "none";
  renderInteractionTranscript(elements.stressTranscriptGroup, elements.stressTranscriptContent, "");

  const refVal = elements.stressRefSelect ? elements.stressRefSelect.value : "";
  const cmpOverride = elements.stressCompareMode ? elements.stressCompareMode.value : "";
  const compareMode = cmpOverride || getActiveCompareMode() || "auto";
  const iters = parseInt(elements.stressIterations ? elements.stressIterations.value : 50, 10) || 50;
  const rawSeed = elements.stressSeedInput ? elements.stressSeedInput.value.trim() : "";
  const parsedSeed = rawSeed !== "" ? parseInt(rawSeed, 10) : null;
  const seed = (parsedSeed !== null && Number.isFinite(parsedSeed)) ? parsedSeed : null;

  try {
    const res = await fetch(`/api/problems/${state.activeContestId}/${state.activeProblemId}/stress-test`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        contest_id: state.activeContestId,
        problem_id: state.activeProblemId,
        lang: state.activeLang,
        brute_ref: refVal || null,
        max_iterations: iters,
        compare_mode: compareMode,
        use_generator: true,
        seed,
      }),
    });

    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Stress test request failed");

    _lastStressSeed = (typeof data.seed === "number") ? data.seed : null;
    if (elements.stressMetaRow) {
      const hasMeta = _lastStressSeed !== null || data.generator_used || data.compare_mode;
      elements.stressMetaRow.style.display = hasMeta ? "flex" : "none";
      if (elements.stressMetaSeed) {
        elements.stressMetaSeed.textContent = _lastStressSeed !== null ? `Seed: ${_lastStressSeed}` : "";
        elements.stressMetaSeed.style.display = _lastStressSeed !== null ? "inline-flex" : "none";
      }
      if (elements.stressMetaGen) {
        elements.stressMetaGen.textContent = data.generator_used ? `Gen: ${data.generator_used}` : "";
        elements.stressMetaGen.style.display = data.generator_used ? "inline-flex" : "none";
      }
      if (elements.stressMetaMode) {
        elements.stressMetaMode.textContent = data.compare_mode ? `Mode: ${data.compare_mode}` : "";
        elements.stressMetaMode.style.display = data.compare_mode ? "inline-flex" : "none";
      }
      if (elements.btnReplayStressSeed) {
        elements.btnReplayStressSeed.style.display = (data.status === "mismatch" && _lastStressSeed !== null) ? "inline-flex" : "none";
      }
    }

    if (data.status === "passed") {
      elements.stressStatusBadge.className = "verdict-badge verdict-ac";
      elements.stressStatusBadge.textContent = "Accepted";
      elements.stressStatusText.textContent = data.message;
      elements.stressCounterexampleDetails.style.display = "none";
    } else if (data.status === "mismatch") {
      elements.stressStatusBadge.className = "verdict-badge verdict-wa";
      elements.stressStatusBadge.textContent = "Mismatch";
      elements.stressStatusText.textContent = data.message || `Discrepancy found at iteration ${data.iteration}!`;
      elements.stressCounterexampleDetails.style.display = "flex";

      if (elements.stressInputContent) elements.stressInputContent.textContent = data.input_text || "(empty)";
      if (elements.stressActualContent) elements.stressActualContent.textContent = data.actual_output || "(empty)";
      if (elements.stressExpectedGroup) {
        const showExp = Boolean(data.expected_output);
        elements.stressExpectedGroup.style.display = showExp ? "flex" : "none";
        if (showExp && elements.stressExpectedContent) elements.stressExpectedContent.textContent = data.expected_output;
      }
      if (elements.stressDiffGroup && elements.stressDiffContent) {
        if (data.diff_message) {
          elements.stressDiffGroup.style.display = "flex";
          elements.stressDiffContent.textContent = data.diff_message;
        } else {
          elements.stressDiffGroup.style.display = "none";
        }
      }
      renderInteractionTranscript(elements.stressTranscriptGroup, elements.stressTranscriptContent, data.interaction_transcript);
    } else {
      elements.stressStatusBadge.className = "verdict-badge verdict-ce";
      elements.stressStatusBadge.textContent = "Error";
      elements.stressStatusText.textContent = data.message || "An error occurred during stress testing.";
      elements.stressCounterexampleDetails.style.display = "none";
    }
  } catch (err) {
    elements.stressStatusBadge.className = "verdict-badge verdict-re";
    elements.stressStatusBadge.textContent = "Error";
    elements.stressStatusText.textContent = err.message;
    elements.stressCounterexampleDetails.style.display = "none";
  } finally {
    btn.disabled = false;
    btn.innerHTML = prevHtml;
    refreshIcons();
  }
}

function renderAllTestsTable() {
  if (!elements.lcAllTestsTable) return;
  const container = elements.lcAllTestsTable;
  container.innerHTML = "";
  if (elements.lcAllTestsLabel) {
    elements.lcAllTestsLabel.textContent = `View all ${state.testResults.length} test results`;
  }

  state.testResults.forEach((tc) => {
    const row = document.createElement("div");
    row.className = "lc-test-row";
    row.innerHTML = `
      <div class="lc-test-row-left">
        <span class="verdict-badge ${getVerdictClass(tc.verdict)}">${escapeHtml(tc.verdict)}</span>
        <span>${escapeHtml(tc.test_name)}</span>
        ${tc.suite === "sample" ? `<span class="badge-tag">Sample</span>` : ""}
      </div>
      <div class="lc-test-row-right">
        <span class="tabular-nums">${tc.time_ms.toFixed(1)} ms</span>
        <span class="tabular-nums">${tc.memory_mb.toFixed(1)} MB</span>
      </div>
    `;
    row.addEventListener("click", () => {
      selectTestcaseDetail(tc);
      container.querySelectorAll(".lc-test-row").forEach((r) => r.classList.remove("active"));
      row.classList.add("active");
    });
    container.appendChild(row);
  });
}

function updateFilterCounts() {
  const all = state.testResults.length;
  const failed = state.testResults.filter((t) => t.verdict !== "AC").length;
  const samples = state.testResults.filter((t) => t.suite === "sample").length;
  const secrets = state.testResults.filter((t) => t.suite === "secret").length;

  if (elements.filterAllCount) elements.filterAllCount.textContent = all;
  if (elements.filterFailedCount) elements.filterFailedCount.textContent = failed;
  if (elements.filterSampleCount) elements.filterSampleCount.textContent = samples;
  if (elements.filterSecretCount) elements.filterSecretCount.textContent = secrets;
}

function applyTestCardFilter(card) {
  const suite = card.dataset.suite;
  const verdict = card.dataset.verdict;
  const filter = state.activeFilter;

  let visible = true;
  if (filter === "failed") {
    visible = verdict !== "AC";
  } else if (filter === "sample") {
    visible = suite === "sample";
  } else if (filter === "secret") {
    visible = suite === "secret";
  }

  card.style.display = visible ? "block" : "none";
}

function escapeHtml(str) {
  if (!str) return "";
  return String(str)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#039;");
}

// =====================================================================
// Custom Input Runner
// =====================================================================

async function runCustomInput() {
  if (!state.activeContestId || !state.activeProblemId) return;

  // Auto-expand console when running custom input
  toggleConsole(true);

  if (!state.isReferenceMode && state.isDirty) {
    await saveCodeToDisk();
  }

  const customInputText = elements.customStdinInput.value;
  const runContestId = state.activeContestId;
  const runProblemId = state.activeProblemId;
  const runLang = state.activeLang;
  const runCodeSnapshot = getEditorCode();
  elements.btnRunCustom.disabled = true;
  elements.customOutputSection.style.display = "none";

  try {
    const payload = {
      contest_id: runContestId,
      problem_id: runProblemId,
      lang: runLang,
      custom_input: customInputText,
      ref_submission: state.activeRefPath,
    };

    const res = await fetch("/api/judge/custom", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });

    if (!res.ok) throw new Error("Custom run request failed");
    const data = await res.json();

    elements.customOutputSection.style.display = "flex";
    elements.customVerdictBadge.textContent = data.verdict;
    elements.customVerdictBadge.className = `verdict-badge ${getVerdictClass(data.verdict)}`;
    elements.customTimeVal.textContent = `${Number(data.time_ms || 0).toFixed(1)} ms`;
    elements.customMemVal.textContent = `${Number(data.memory_mb || 0).toFixed(1)} MB`;

    elements.customStdoutPre.textContent = data.stdout_preview || "(empty stdout)";

    if (data.stderr_preview) {
      elements.customStderrBox.style.display = "flex";
      elements.customStderrPre.textContent = data.stderr_preview;
    } else {
      elements.customStderrBox.style.display = "none";
    }

    recordRunHistory({
      contestId: runContestId,
      problemId: runProblemId,
      kind: "Custom Run",
      suite: "custom_stdin",
      lang: runLang,
      verdict: data.verdict,
      passed: data.verdict === "AC" ? 1 : 0,
      total: 1,
      maxTimeMs: data.time_ms,
      maxMemoryMb: data.memory_mb,
      customRun: {
        input: customInputText,
        stdout: data.stdout_preview || "",
        stderr: data.stderr_preview || "",
        verdict: data.verdict,
      },
      code: runCodeSnapshot,
    });
  } catch (err) {
    alert(`Error running custom input: ${err.message}`);
  } finally {
    elements.btnRunCustom.disabled = false;
  }
}

async function uploadZipFile(file) {
  if (!file) return;

  const formData = new FormData();
  formData.append("file", file);

  elements.btnUpload.disabled = true;
  elements.btnUpload.innerHTML = "<i data-lucide='refresh-cw' class='icon-sync'></i> Uploading...";
  refreshIcons();

  try {
    const res = await fetch("/api/contests/upload", {
      method: "POST",
      body: formData,
    });

    if (!res.ok) {
      const err = await res.json();
      throw new Error(err.detail || "Upload failed");
    }

    const contestMeta = await res.json();
    await loadContestsList();
    await selectContest(contestMeta.contest_id);
  } catch (err) {
    alert(`Archive upload error: ${err.message}`);
  } finally {
    elements.btnUpload.disabled = false;
    elements.btnUpload.innerHTML = "<i data-lucide='upload'></i> <span>Upload Archive</span>";
    elements.uploadInput.value = "";
    refreshIcons();
  }
}

async function generateNewMockQuiz() {
  const existingMockTimer = state.timer.contests["mock-quiz"];
  const hasProgress = Boolean(
    existingMockTimer &&
    (existingMockTimer.contestElapsedSec > 0 ||
      Object.values(existingMockTimer.problems || {}).some((pt) => pt && (pt.elapsedSec > 0 || pt.solved)))
  );

  if (hasProgress && !confirm("Generate a brand-new 4-question Mock Quiz? This will reset your current Mock Quiz code and timer.")) {
    return;
  }

  const btn = elements.btnMockQuiz;
  const prevHtml = btn ? btn.innerHTML : "";
  if (btn) {
    btn.disabled = true;
    btn.innerHTML = "<i data-lucide='refresh-cw' class='icon-sync'></i>";
    refreshIcons();
  }

  try {
    if (state.activeContestId === "mock-quiz" && state.timer.isRunning) {
      pauseTimer();
    }

    const res = await fetch("/api/contests/mock-quiz", { method: "POST" });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.detail || "Failed to generate mock quiz");
    }
    const contestMeta = await res.json();

    // Reset local browser state for mock-quiz so the new quiz starts clean
    try {
      localStorage.removeItem("localcp_problem_statuses_mock-quiz");
    } catch (e) {}
    delete state.timer.contests["mock-quiz"];
    saveTimersMap();
    Object.keys(state.submissionHistoryMap).forEach((k) => {
      if (k.startsWith("mock-quiz/")) {
        delete state.submissionHistoryMap[k];
      }
    });
    Object.keys(state.acceptedCodeMap).forEach((k) => {
      if (k.startsWith("mock-quiz/")) {
        delete state.acceptedCodeMap[k];
        delete state.acceptedMetaMap[k];
      }
    });
    saveSubmissionHistoryMap();
    delete state.checklist.contests["mock-quiz"];
    saveChecklist({ syncServer: true });
    Object.keys(state.solutionsCache).forEach((k) => {
      if (k.startsWith("mock-quiz/")) {
        delete state.solutionsCache[k];
      }
    });

    state.activeContestId = contestMeta.contest_id;
    await loadContestsList();
    updateTimerDisplay();
    updateContestChecklistUI();
  } catch (err) {
    alert(`Could not generate Mock Quiz: ${err.message}`);
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.innerHTML = prevHtml;
      refreshIcons();
    }
  }
}

function updateRestoreOriginalButton() {
  if (!elements.btnRestoreOriginal) return;
  const prob = state.activeProblem;
  const langKey = normalizeSupportedLang(state.activeLang);
  const hasOriginal = Boolean(prob && prob.is_practice && prob.source_file_map && prob.source_file_map[langKey]);
  elements.btnRestoreOriginal.style.display = hasOriginal ? "inline-flex" : "none";
}

async function resetWorkspaceCode(mode = "blank") {
  if (!state.activeContestId || !state.activeProblemId) return;
  const isOriginal = mode === "original";
  const promptText = isOriginal
    ? "Restore your editable workspace copy from the original file in your practice folder?"
    : "Reset the active editor file to a clean blank starter template?";
  if (!confirm(promptText)) return;

  try {
    const res = await fetch(`/api/problems/${state.activeContestId}/${state.activeProblemId}/reset-workspace`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ lang: state.activeLang, mode }),
    });
    if (!res.ok) throw new Error("Failed to reset workspace file");
    const data = await res.json();
    state.activeRefPath = null;
    if (elements.refSubmissionSelect) elements.refSubmissionSelect.value = "";
    state.isReferenceMode = false;
    setEditorCode(data.code, data.lang);
    state.lastModified = data.last_modified;
    if (elements.saveIndicator) {
      elements.saveIndicator.textContent = isOriginal ? "Restored Copy!" : "Template Reset!";
      setTimeout(() => setDirty(false), 1800);
    }
  } catch (err) {
    alert(`Reset failed: ${err.message}`);
  }
}

function setPracticeModalStatus(msg, isError = false) {
  if (!elements.practiceModalStatus) return;
  if (!msg) {
    elements.practiceModalStatus.style.display = "none";
    elements.practiceModalStatus.textContent = "";
    return;
  }
  elements.practiceModalStatus.style.display = "block";
  elements.practiceModalStatus.textContent = msg;
  elements.practiceModalStatus.style.borderColor = isError ? "rgba(239, 68, 68, 0.35)" : "rgba(59, 130, 246, 0.3)";
  elements.practiceModalStatus.style.backgroundColor = isError ? "rgba(239, 68, 68, 0.1)" : "rgba(59, 130, 246, 0.1)";
  elements.practiceModalStatus.style.color = isError ? "#FCA5A5" : "#93C5FD";
}

function renderPracticeFoldersList(folders) {
  if (!elements.practiceFoldersList) return;
  elements.practiceFoldersList.innerHTML = "";
  if (!Array.isArray(folders) || folders.length === 0) {
    elements.practiceFoldersList.innerHTML = `<div class="custom-tests-empty">No linked CP practice folders yet. Enter a local folder path above (for example C:\\Users\\you\\CP-Practice or ~/cp-practice).</div>`;
    updateOnboardingSummary(state.systemStatus, 0);
    return;
  }
  updateOnboardingSummary(state.systemStatus, folders.length);

  folders.forEach((f) => {
    const card = document.createElement("div");
    card.className = "practice-folder-card";
    const statusText = f.exists ? `${f.sheet_count} sheets • ${f.problem_count} problems` : "Folder missing on disk";
    card.innerHTML = `
      <div class="practice-folder-meta">
        <div class="practice-folder-title-row">
          <span class="practice-folder-label">${escapeHtml(f.label)}</span>
          <span class="practice-folder-counts">${escapeHtml(statusText)}</span>
        </div>
        <div class="practice-folder-path" title="${escapeHtml(f.path)}">${escapeHtml(f.path)}</div>
      </div>
      <button type="button" class="btn btn-xs btn-outline-subtle btn-unlink-folder" title="Unlink folder (never deletes files on disk)">Unlink</button>
    `;
    card.querySelector(".btn-unlink-folder").addEventListener("click", async () => {
      if (!confirm(`Unlink "${f.path}" from Local CP Judge? (Your files on disk will NOT be touched.)`)) return;
      try {
        const res = await fetch(`/api/practice/folders?path=${encodeURIComponent(f.path)}`, { method: "DELETE" });
        if (!res.ok) throw new Error("Failed to unlink folder");
        const data = await res.json();
        renderPracticeFoldersList(data.folders || []);
        setPracticeModalStatus(`Unlinked ${f.path}`);
        await loadContestsList();
      } catch (err) {
        setPracticeModalStatus(err.message, true);
      }
    });
    elements.practiceFoldersList.appendChild(card);
  });
  refreshIcons();
}

function closePracticeFoldersModal() {
  if (!elements.practiceFoldersModal) return;
  elements.practiceFoldersModal.style.display = "none";
  if (elements.btnPracticeFolders) elements.btnPracticeFolders.focus();
}

async function openPracticeFoldersModal() {
  if (!elements.practiceFoldersModal) return;
  setPracticeModalStatus("");
  elements.practiceFoldersModal.style.display = "flex";
  updateOnboardingSummary(state.systemStatus);
  await loadPracticeSettings();
  try {
    const res = await fetch("/api/practice/folders");
    if (res.ok) {
      renderPracticeFoldersList(await res.json());
    }
  } catch (err) {
    setPracticeModalStatus("Failed to load linked folders.", true);
  }
  refreshIcons();
  if (elements.practiceFolderInput) {
    elements.practiceFolderInput.focus();
  }
}

async function linkPracticeFolderFromInput() {
  if (!elements.practiceFolderInput || !elements.btnLinkPracticeFolder) return;
  const folderPath = elements.practiceFolderInput.value.trim();
  if (!folderPath) return;
  elements.btnLinkPracticeFolder.disabled = true;
  setPracticeModalStatus("Scanning folder...");
  try {
    const res = await fetch("/api/practice/folders", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path: folderPath }),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.detail || "Failed to link folder");
    }
    const item = await res.json();
    const listRes = await fetch("/api/practice/folders");
    if (listRes.ok) renderPracticeFoldersList(await listRes.json());
    setPracticeModalStatus(`Linked "${item.label}": ${item.sheet_count} sheets, ${item.problem_count} problems.`);
    await loadContestsList();
  } catch (err) {
    setPracticeModalStatus(err.message, true);
  } finally {
    elements.btnLinkPracticeFolder.disabled = false;
  }
}

async function rescanPracticeFolders() {
  if (!elements.btnRescanPracticeFolders) return;
  elements.btnRescanPracticeFolders.disabled = true;
  setPracticeModalStatus("Rescanning all linked practice directories...");
  try {
    const res = await fetch("/api/practice/folders/rescan", { method: "POST" });
    if (!res.ok) throw new Error("Rescan failed");
    const folders = await res.json();
    renderPracticeFoldersList(folders);
    await loadContestsList(state.activeContestId);
    setPracticeModalStatus("Rescan complete! New files & .cph sample tests updated.");
  } catch (err) {
    setPracticeModalStatus(err.message, true);
  } finally {
    elements.btnRescanPracticeFolders.disabled = false;
  }
}

async function enrichPracticeCfMetadata() {
  if (!elements.btnEnrichCfMetadata) return;
  elements.btnEnrichCfMetadata.disabled = true;
  setPracticeModalStatus("Fetching Codeforces API problemset titles, ratings & tags...");
  try {
    const res = await fetch("/api/practice/enrich-cf?force=true", { method: "POST" });
    const data = await res.json();
    if (data.folders) renderPracticeFoldersList(data.folders);
    setPracticeModalStatus(data.message || "Codeforces sync completed.", !data.success);
    if (data.success) {
      const keepProbId = state.activeProblemId;
      await loadContestsList(state.activeContestId);
      if (state.activeContestId && keepProbId) {
        await selectContest(state.activeContestId, keepProbId);
      }
    }
  } catch (err) {
    setPracticeModalStatus(`Sync error: ${err.message}`, true);
  } finally {
    elements.btnEnrichCfMetadata.disabled = false;
  }
}

async function fetchAllCsesStatements() {
  if (!elements.btnFetchAllCses) return;
  elements.btnFetchAllCses.disabled = true;
  setPracticeModalStatus("Fetching CSES problem statements & sample testcases...");
  try {
    const res = await fetch("/api/practice/fetch-all-cses", { method: "POST" });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "CSES fetch failed");
    setPracticeModalStatus(`CSES fetch complete: ${data.fetched || 0} statement(s) cached offline (${data.failed || 0} skipped/failed).`);
    if (state.activeProblem && state.activeProblem.platform === "cses") {
      await updateStatementViewer();
      await loadSampleTestsList();
    }
  } catch (err) {
    setPracticeModalStatus(`CSES error: ${err.message}`, true);
  } finally {
    elements.btnFetchAllCses.disabled = false;
  }
}

async function loadPracticeSettings() {
  try {
    const res = await fetch("/api/practice/settings");
    if (!res.ok) return;
    const data = await res.json();
    state.cfHandle = data.cf_handle || "";
    if (elements.cfHandleInput && !elements.cfHandleInput.value) {
      elements.cfHandleInput.value = state.cfHandle;
    }
  } catch (err) {
    // Ignore transient settings read failure
  }
}

async function syncCfVerdicts(handleOverride = null, fromSubmitBar = false) {
  let handle = (handleOverride || (elements.cfHandleInput ? elements.cfHandleInput.value : "") || state.cfHandle || "").trim();
  if (!handle) {
    if (fromSubmitBar) {
      handle = (prompt("Enter your Codeforces handle to check accepted submissions:", state.cfHandle || "") || "").trim();
      if (!handle) return;
    } else {
      setPracticeModalStatus("Enter your Codeforces handle first (e.g. tourist).", true);
      return;
    }
  }
  state.cfHandle = handle;
  if (elements.cfHandleInput) elements.cfHandleInput.value = handle;

  if (fromSubmitBar && elements.practiceSubmitMsg) {
    elements.practiceSubmitMsg.style.display = "inline-block";
    elements.practiceSubmitMsg.textContent = `Checking Codeforces submissions for ${handle}...`;
  } else {
    setPracticeModalStatus(`Fetching Codeforces submissions for "${handle}"...`);
  }
  if (elements.btnSyncCfVerdicts) elements.btnSyncCfVerdicts.disabled = true;
  if (elements.btnVerifyCfVerdict) elements.btnVerifyCfVerdict.disabled = true;

  try {
    const res = await fetch(`/api/practice/sync-cf-verdicts?handle=${encodeURIComponent(handle)}`, { method: "POST" });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Failed to query Codeforces API");

    let activeMatched = false;
    (data.matched_problems || []).forEach((m) => {
      setProblemChecklistState(m.contest_id, m.problem_id, true, "cf_api");
      if (m.problem_id) {
        if (m.contest_id === state.activeContestId) {
          state.problemStatuses[m.problem_id] = { verdict: "AC", timestamp: Date.now() };
          if (m.problem_id === state.activeProblemId) activeMatched = true;
        }
      }
    });
    saveProblemStatuses();
    if (state.contestMeta && state.contestMeta.problems) {
      renderProblemTabs(state.contestMeta.problems);
    }
    updateProblemStatusPill();

    const msg = data.message || `Synced ${handle}.`;
    if (fromSubmitBar && elements.practiceSubmitMsg) {
      elements.practiceSubmitMsg.style.display = "inline-block";
      elements.practiceSubmitMsg.textContent = activeMatched
        ? `Verified AC on Codeforces for ${handle}! Checklist updated.`
        : `${msg} (Current problem not yet AC on ${handle}.)`;
    } else {
      setPracticeModalStatus(msg, !data.success);
    }
  } catch (err) {
    if (fromSubmitBar && elements.practiceSubmitMsg) {
      elements.practiceSubmitMsg.style.display = "inline-block";
      elements.practiceSubmitMsg.textContent = `CF verify failed: ${err.message}`;
    } else {
      setPracticeModalStatus(err.message, true);
    }
  } finally {
    if (elements.btnSyncCfVerdicts) elements.btnSyncCfVerdicts.disabled = false;
    if (elements.btnVerifyCfVerdict) elements.btnVerifyCfVerdict.disabled = false;
  }
}

async function ensureImportToken() {
  if (state.importToken) return state.importToken;
  try {
    const res = await fetch("/api/practice/bookmarklet-token");
    if (res.ok) {
      const data = await res.json();
      if (data && typeof data.token === "string") {
        state.importToken = data.token.replace(/[^a-fA-F0-9]/g, "");
      }
    }
  } catch (e) {}
  return state.importToken;
}

function buildImportBookmarkletHref() {
  const apiUrl = `${window.location.origin}/api/practice/import-from-url`;
  const tok = String(state.importToken || "").replace(/[^a-fA-F0-9]/g, "");
  const parts = [
    "(function(){",
    "var h=location.hostname;",
    "var stmt=document.querySelector('#task-statement .lang-en')||document.querySelector('#task-statement')||document.querySelector('.problem-statement')||document.querySelector('#problem-statement')||document.querySelector('[class*=\"problem-statement\"]')||document.querySelector('div.md')||document.querySelector('.content');",
    "var html=stmt?stmt.outerHTML:'';",
    "var text=(stmt?stmt.innerText:document.body.innerText)||'';",
    "var samples=[];",
    "if(/atcoder\\.jp$/i.test(h)&&stmt){",
    "var im={},om={};",
    "stmt.querySelectorAll('section').forEach(function(sec){",
    "var hd=sec.querySelector('h3');var pre=sec.querySelector('pre');",
    "if(!hd||!pre)return;",
    "var ht=hd.innerText||'';",
    "var mi=ht.match(/Sample\\s+Input\\s*(\\d+)/i);if(mi)im[mi[1]]=pre.innerText.trimEnd()+'\\n';",
    "var mo=ht.match(/Sample\\s+Output\\s*(\\d+)/i);if(mo)om[mo[1]]=pre.innerText.trimEnd()+'\\n';",
    "});",
    "Object.keys(im).sort(function(a,b){return Number(a)-Number(b);}).forEach(function(k){if(om[k]!==undefined)samples.push({input:im[k],output:om[k]});});",
    "}else{",
    "document.querySelectorAll('.sample-test').forEach(function(box){",
    "var ins=box.querySelectorAll('.input pre');",
    "var outs=box.querySelectorAll('.output pre');",
    "for(var i=0;i<Math.min(ins.length,outs.length);i++){",
    "var lines=ins[i].querySelectorAll('div.test-example-line');",
    "var inTxt=lines.length?Array.from(lines).map(function(d){return d.innerText;}).join('\\n'):ins[i].innerText;",
    "samples.push({input:inTxt.trimEnd()+'\\n',output:outs[i].innerText.trimEnd()+'\\n'});",
    "}",
    "});",
    "}",
    "var tEl=document.querySelector('.problem-statement .header .title')||document.querySelector('span.h2')||document.querySelector('h1');",
    "var title=tEl?tEl.innerText.trim():document.title;",
    `fetch('${apiUrl}',{method:'POST',headers:{'Content-Type':'application/json','X-Import-Token':'${tok}'},body:JSON.stringify({url:location.href,title:title,statement_html:html,raw_text:text,samples:samples})})`,
    ".then(function(r){return r.json();})",
    ".then(function(d){alert('Local CP Judge: '+(d.message||(d.detail||(d.success?'Imported!':'Failed'))));})",
    `.catch(function(e){alert('Local CP Judge error (is server running at ${window.location.origin}?): '+e);});`,
    "})();",
  ];
  return "javascript:" + encodeURIComponent(parts.join(""));
}

function setImportModalStatus(msg, isError = false) {
  if (!elements.importModalStatus) return;
  if (!msg) {
    elements.importModalStatus.style.display = "none";
    elements.importModalStatus.textContent = "";
    return;
  }
  elements.importModalStatus.style.display = "block";
  elements.importModalStatus.textContent = msg;
  elements.importModalStatus.className = `practice-modal-status${isError ? " error" : ""}`;
}

async function openImportStatementModal() {
  if (!elements.importStatementModal) return;
  setImportModalStatus("");
  if (elements.importStatementTextarea) elements.importStatementTextarea.value = "";
  await ensureImportToken();
  if (elements.bookmarkletDragLink) {
    elements.bookmarkletDragLink.setAttribute("href", buildImportBookmarkletHref());
  }
  if (elements.btnOpenCurrentExt) {
    const ext = state.activeProblem && state.activeProblem.external_url;
    elements.btnOpenCurrentExt.style.display = ext ? "inline-flex" : "none";
  }
  elements.importStatementModal.style.display = "flex";
  refreshIcons();
}

async function saveImportedStatement() {
  if (!state.activeContestId || !state.activeProblemId || !elements.importStatementTextarea) return;
  const raw = elements.importStatementTextarea.value.trim();
  if (!raw) {
    setImportModalStatus("Paste problem text or HTML first before saving.", true);
    return;
  }
  const looksLikeHtml = /<(div|p|section|html|article)\b/i.test(raw);
  const payload = {
    contest_id: state.activeContestId,
    problem_id: state.activeProblemId,
    url: (state.activeProblem && state.activeProblem.external_url) || null,
    title: (state.activeProblem && state.activeProblem.name) || null,
    statement_html: looksLikeHtml ? raw : null,
    raw_text: looksLikeHtml ? null : raw,
    samples: [],
  };

  if (elements.btnSaveImportedStatement) elements.btnSaveImportedStatement.disabled = true;
  setImportModalStatus("Saving statement & extracting sample tests...");
  try {
    const res = await fetch("/api/practice/import-statement", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Import failed");
    setImportModalStatus(data.message || "Statement saved offline!", !data.success);
    if (data.success) {
      const keepProblemId = state.activeProblemId;
      await selectContest(state.activeContestId, keepProblemId);
      setTimeout(() => {
        if (elements.importStatementModal) elements.importStatementModal.style.display = "none";
      }, 650);
    }
  } catch (err) {
    setImportModalStatus(`Error: ${err.message}`, true);
  } finally {
    if (elements.btnSaveImportedStatement) elements.btnSaveImportedStatement.disabled = false;
  }
}

function copyTextSyncFallback(text) {
  if (!text) return false;
  try {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.setAttribute("readonly", "");
    ta.style.position = "fixed";
    ta.style.top = "-9999px";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    const ok = document.execCommand("copy");
    document.body.removeChild(ta);
    return Boolean(ok);
  } catch (err) {
    return false;
  }
}

function submitPracticeOnExternalJudge() {
  const prob = state.activeProblem;
  if (!prob) return;
  if (!state.isReferenceMode && state.isDirty) {
    saveCodeToDisk();
  }
  const code = getEditorCode();
  const submitUrl = prob.cf_submit_url || prob.external_url;

  // Perform copy synchronously and open new tab immediately inside click gesture so popup blockers never block it
  let copied = copyTextSyncFallback(code);
  if (code && navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(code).catch(() => {});
    copied = true;
  }

  let opened = null;
  if (submitUrl) {
    opened = window.open(submitUrl, "_blank", "noopener");
  }

  if (prob.platform === "codeforces" && state.cfHandle && copied) {
    state._pendingCfVerifyAt = Date.now();
    state._pendingCfProblemKey = `${state.activeContestId}/${prob.problem_id}`;
  }

  if (elements.btnCopySubmitExt && copied) {
    const span = elements.btnCopySubmitExt.querySelector("span");
    if (span) {
      const prev = span.textContent;
      span.textContent = opened ? "Copied & Opened!" : "Copied!";
      setTimeout(() => { span.textContent = prev || "Copy & Submit"; }, 1800);
    }
  }

  if (elements.practiceSubmitMsg) {
    elements.practiceSubmitMsg.style.display = "inline-block";
    if (!submitUrl) {
      elements.practiceSubmitMsg.textContent = copied
        ? "Workspace code copied to clipboard! (No external submit URL found for this file.)"
        : "No external submit URL found for this problem.";
    } else if (!opened) {
      elements.practiceSubmitMsg.textContent = copied
        ? `Code copied! Popup blocked — open: ${submitUrl}`
        : `Popup blocked — open: ${submitUrl}`;
    } else {
      elements.practiceSubmitMsg.textContent = copied
        ? "Saved, copied to clipboard & online judge Submit page opened! We'll auto-check CF verdict when you return."
        : "Opened online judge Submit page. Paste your solution and submit there.";
    }
  }
}

// =====================================================================
// CP Snippets, AlgoLens DSA Visualizer, Export AC ZIP & Ctrl+K Palette
// =====================================================================

const CP_SNIPPETS = {
  fastio: {
    python: `import sys\ninput = sys.stdin.readline\n\ndef solve():\n    pass\n\nsolve()\n`,
    cpp: `ios::sync_with_stdio(false);\ncin.tie(nullptr);\n`,
    java: `BufferedReader br = new BufferedReader(new InputStreamReader(System.in));\nStringTokenizer st;\n`,
  },
  bsearch: {
    python: `lo, hi = 0, n - 1\nans = -1\nwhile lo <= hi:\n    mid = (lo + hi) // 2\n    if check(mid):\n        ans = mid\n        hi = mid - 1\n    else:\n        lo = mid + 1\n`,
    cpp: `long long lo = 0, hi = 1e9, ans = -1;\nwhile (lo <= hi) {\n    long long mid = lo + (hi - lo) / 2;\n    if (check(mid)) {\n        ans = mid;\n        hi = mid - 1;\n    } else {\n        lo = mid + 1;\n    }\n}\n`,
    java: `long lo = 0, hi = 1_000_000_000L, ans = -1;\nwhile (lo <= hi) {\n    long mid = lo + (hi - lo) / 2;\n    if (check(mid)) {\n        ans = mid;\n        hi = mid - 1;\n    } else {\n        lo = mid + 1;\n    }\n}\n`,
  },
  bfs_dfs: {
    python: `from collections import deque\n\ndist = [-1] * (n + 1)\nq = deque([start])\ndist[start] = 0\nwhile q:\n    u = q.popleft()\n    for v in adj[u]:\n        if dist[v] == -1:\n            dist[v] = dist[u] + 1\n            q.append(v)\n`,
    cpp: `vector<int> dist(n + 1, -1);\nqueue<int> q;\ndist[start] = 0;\nq.push(start);\nwhile (!q.empty()) {\n    int u = q.front(); q.pop();\n    for (int v : adj[u]) {\n        if (dist[v] == -1) {\n            dist[v] = dist[u] + 1;\n            q.push(v);\n        }\n    }\n}\n`,
    java: `int[] dist = new int[n + 1];\nArrays.fill(dist, -1);\nArrayDeque<Integer> q = new ArrayDeque<>();\ndist[start] = 0;\nq.add(start);\nwhile (!q.isEmpty()) {\n    int u = q.poll();\n    for (int v : adj[u]) {\n        if (dist[v] == -1) {\n            dist[v] = dist[u] + 1;\n            q.add(v);\n        }\n    }\n}\n`,
  },
  dijkstra: {
    python: `import heapq\nINF = 10**18\ndist = [INF] * (n + 1)\ndist[start] = 0\npq = [(0, start)]\nwhile pq:\n    d, u = heapq.heappop(pq)\n    if d != dist[u]:\n        continue\n    for v, w in adj[u]:\n        if d + w < dist[v]:\n            dist[v] = d + w\n            heapq.heappush(pq, (dist[v], v))\n`,
    cpp: `const long long INF = 4e18;\nvector<long long> dist(n + 1, INF);\npriority_queue<pair<long long, int>, vector<pair<long long, int>>, greater<>> pq;\ndist[start] = 0;\npq.push({0, start});\nwhile (!pq.empty()) {\n    auto [d, u] = pq.top(); pq.pop();\n    if (d != dist[u]) continue;\n    for (auto [v, w] : adj[u]) {\n        if (d + w < dist[v]) {\n            dist[v] = d + w;\n            pq.push({dist[v], v});\n        }\n    }\n}\n`,
    java: `long INF = (long) 4e18;\nlong[] dist = new long[n + 1];\nArrays.fill(dist, INF);\nPriorityQueue<long[]> pq = new PriorityQueue<>(Comparator.comparingLong(a -> a[0]));\ndist[start] = 0;\npq.add(new long[]{0, start});\nwhile (!pq.isEmpty()) {\n    long[] cur = pq.poll();\n    long d = cur[0]; int u = (int) cur[1];\n    if (d != dist[u]) continue;\n    for (int[] e : adj[u]) {\n        if (d + e[1] < dist[e[0]]) {\n            dist[e[0]] = d + e[1];\n            pq.add(new long[]{dist[e[0]], e[0]});\n        }\n    }\n}\n`,
  },
  dsu: {
    python: `class DSU:\n    def __init__(self, n):\n        self.p = list(range(n + 1))\n        self.sz = [1] * (n + 1)\n    def find(self, x):\n        while self.p[x] != x:\n            self.p[x] = self.p[self.p[x]]\n            x = self.p[x]\n        return x\n    def unite(self, a, b):\n        a, b = self.find(a), self.find(b)\n        if a == b:\n            return False\n        if self.sz[a] < self.sz[b]:\n            a, b = b, a\n        self.p[b] = a\n        self.sz[a] += self.sz[b]\n        return True\n`,
    cpp: `struct DSU {\n    vector<int> p, sz;\n    DSU(int n) : p(n + 1), sz(n + 1, 1) { iota(p.begin(), p.end(), 0); }\n    int find(int x) { return p[x] == x ? x : p[x] = find(p[x]); }\n    bool unite(int a, int b) {\n        a = find(a); b = find(b);\n        if (a == b) return false;\n        if (sz[a] < sz[b]) swap(a, b);\n        p[b] = a; sz[a] += sz[b];\n        return true;\n    }\n};\n`,
    java: `static class DSU {\n    int[] p, sz;\n    DSU(int n) { p = new int[n + 1]; sz = new int[n + 1]; for (int i = 0; i <= n; i++) { p[i] = i; sz[i] = 1; } }\n    int find(int x) { return p[x] == x ? x : (p[x] = find(p[x])); }\n    boolean unite(int a, int b) {\n        a = find(a); b = find(b);\n        if (a == b) return false;\n        if (sz[a] < sz[b]) { int t = a; a = b; b = t; }\n        p[b] = a; sz[a] += sz[b];\n        return true;\n    }\n}\n`,
  },
  prefix: {
    python: `pref = [0] * (n + 1)\nfor i in range(n):\n    pref[i + 1] = pref[i] + a[i]\n# sum [l, r]: pref[r + 1] - pref[l]\n`,
    cpp: `vector<long long> pref(n + 1, 0);\nfor (int i = 0; i < n; i++) pref[i + 1] = pref[i] + a[i];\n// sum [l, r]: pref[r + 1] - pref[l]\n`,
    java: `long[] pref = new long[n + 1];\nfor (int i = 0; i < n; i++) pref[i + 1] = pref[i] + a[i];\n// sum [l, r]: pref[r + 1] - pref[l]\n`,
  },
};

const BUILTIN_SNIPPET_LABELS = [
  { key: "fastio", label: "Fast I/O Template" },
  { key: "bsearch", label: "Binary Search" },
  { key: "bfs_dfs", label: "Graph BFS / DFS" },
  { key: "dijkstra", label: "Dijkstra Shortest Path" },
  { key: "dsu", label: "DSU (Union-Find)" },
  { key: "prefix", label: "2D / 1D Prefix Sum" },
];

state.customSnippets = state.customSnippets || [];
let _snippetsMaxCount = 100;
let _snippetsFilterLang = "all";
let _activeSnippetEditId = null;
let _snippetsOpenerEl = null;

function insertTextIntoActiveEditor(text) {
  if (!text || state.isReferenceMode) return;
  if (state.monacoEditor) {
    const selection = state.monacoEditor.getSelection();
    state.monacoEditor.executeEdits("cp-snippet", [{ range: selection, text, forceMoveMarkers: true }]);
    state.monacoEditor.focus();
  } else if (elements.editorFallback) {
    const ta = elements.editorFallback;
    const s = ta.selectionStart || 0;
    const e = ta.selectionEnd || 0;
    ta.value = ta.value.slice(0, s) + text + ta.value.slice(e);
    ta.selectionStart = ta.selectionEnd = s + text.length;
    ta.focus();
  }
  state.isDirty = true;
  if (elements.saveIndicator) {
    elements.saveIndicator.textContent = "Unsaved";
    elements.saveIndicator.className = "save-indicator saving";
  }
  saveCodeToDisk();
}

function insertCpSnippet(snippetKey) {
  if (snippetKey === "__manage__") {
    openSnippetsModal();
    return;
  }
  if (snippetKey.startsWith("custom:")) {
    const id = snippetKey.slice(7);
    const found = (state.customSnippets || []).find((s) => s.id === id);
    if (found) insertTextIntoActiveEditor(found.code);
    return;
  }
  const pack = CP_SNIPPETS[snippetKey];
  if (!pack || state.isReferenceMode) return;
  const lang = normalizeSupportedLang(state.activeLang);
  const text = pack[lang] || pack.python || "";
  insertTextIntoActiveEditor(text);
}

function renderSnippetSelectMenu() {
  if (!elements.snippetSelect) return;
  const activeLang = normalizeSupportedLang(state.activeLang);
  const langLabel = activeLang === "cpp" ? "C++" : activeLang === "java" ? "Java" : "Python";
  elements.snippetSelect.innerHTML = "";

  const placeholder = document.createElement("option");
  placeholder.value = "";
  placeholder.textContent = "+ Snippet";
  elements.snippetSelect.appendChild(placeholder);

  const builtGroup = document.createElement("optgroup");
  builtGroup.label = "Built-in";
  BUILTIN_SNIPPET_LABELS.forEach(({ key, label }) => {
    const opt = document.createElement("option");
    opt.value = key;
    opt.textContent = label;
    builtGroup.appendChild(opt);
  });
  elements.snippetSelect.appendChild(builtGroup);

  const matchingCustom = (state.customSnippets || []).filter((s) => s.lang === activeLang);
  if (matchingCustom.length > 0) {
    const myGroup = document.createElement("optgroup");
    myGroup.label = `My Snippets (${langLabel})`;
    matchingCustom.forEach((s) => {
      const opt = document.createElement("option");
      opt.value = `custom:${s.id}`;
      opt.textContent = s.title;
      myGroup.appendChild(opt);
    });
    elements.snippetSelect.appendChild(myGroup);
  }

  const manageOpt = document.createElement("option");
  manageOpt.value = "__manage__";
  manageOpt.textContent = "Manage My Snippets…";
  elements.snippetSelect.appendChild(manageOpt);
}

async function loadCustomSnippets() {
  try {
    const res = await fetch("/api/snippets");
    if (!res.ok) return;
    const data = await res.json();
    state.customSnippets = Array.isArray(data.snippets) ? data.snippets : [];
    _snippetsMaxCount = typeof data.max_snippets === "number" ? data.max_snippets : 100;
    renderSnippetSelectMenu();
    if (elements.snippetsCountNote) {
      elements.snippetsCountNote.textContent = `${state.customSnippets.length} / ${_snippetsMaxCount} snippets saved per user`;
    }
    if (elements.snippetsModal && elements.snippetsModal.style.display !== "none") {
      renderSnippetsModalList();
    }
  } catch (e) {}
}

function setSnippetsModalStatus(msg, kind = "") {
  if (!elements.snippetsModalStatus) return;
  if (!msg) {
    elements.snippetsModalStatus.textContent = "";
    elements.snippetsModalStatus.className = "checker-modal-status";
    return;
  }
  elements.snippetsModalStatus.textContent = msg;
  elements.snippetsModalStatus.className = `checker-modal-status${kind ? " is-" + kind : ""}`;
}

function resetSnippetForm() {
  _activeSnippetEditId = null;
  if (elements.snippetTitleInput) elements.snippetTitleInput.value = "";
  if (elements.snippetLangSelect) elements.snippetLangSelect.value = normalizeSupportedLang(state.activeLang);
  if (elements.snippetCategoryInput) elements.snippetCategoryInput.value = "Custom";
  if (elements.snippetCodeEditor) elements.snippetCodeEditor.value = "";
  if (elements.btnDeleteSnippet) elements.btnDeleteSnippet.style.display = "none";
  setSnippetsModalStatus("");
  renderSnippetsModalList();
}

function selectSnippetForEdit(item) {
  _activeSnippetEditId = item.id;
  if (elements.snippetTitleInput) elements.snippetTitleInput.value = item.title || "";
  if (elements.snippetLangSelect) elements.snippetLangSelect.value = item.lang || "cpp";
  if (elements.snippetCategoryInput) elements.snippetCategoryInput.value = item.category || "Custom";
  if (elements.snippetCodeEditor) elements.snippetCodeEditor.value = item.code || "";
  if (elements.btnDeleteSnippet) elements.btnDeleteSnippet.style.display = "inline-flex";
  setSnippetsModalStatus("");
  renderSnippetsModalList();
}

function renderSnippetsModalList() {
  if (!elements.snippetsList) return;
  const q = ((elements.snippetsSearchInput && elements.snippetsSearchInput.value) || "").trim().toLowerCase();
  const list = (state.customSnippets || []).filter((item) => {
    if (_snippetsFilterLang !== "all" && item.lang !== _snippetsFilterLang) return false;
    if (!q) return true;
    return `${item.title} ${item.category} ${item.lang}`.toLowerCase().includes(q);
  });

  elements.snippetsList.innerHTML = "";
  if (elements.snippetsCountNote) {
    elements.snippetsCountNote.textContent = `${(state.customSnippets || []).length} / ${_snippetsMaxCount} snippets saved per user`;
  }
  if (list.length === 0) {
    const empty = document.createElement("div");
    empty.className = "snippets-empty";
    empty.textContent = (state.customSnippets || []).length === 0
      ? "No custom snippets yet. Write one on the right and click Save Snippet."
      : "No snippets match this filter.";
    elements.snippetsList.appendChild(empty);
    return;
  }

  list.forEach((item) => {
    const card = document.createElement("div");
    card.className = `snippet-list-item${item.id === _activeSnippetEditId ? " active" : ""}`;

    const top = document.createElement("div");
    top.className = "snippet-item-top";
    const titleEl = document.createElement("span");
    titleEl.className = "snippet-item-title";
    titleEl.textContent = item.title;
    const badge = document.createElement("span");
    badge.className = "snippet-lang-badge";
    badge.textContent = item.lang === "cpp" ? "C++" : item.lang === "java" ? "Java" : "Py";
    top.append(titleEl, badge);

    const bottom = document.createElement("div");
    bottom.className = "snippet-item-bottom";
    const catEl = document.createElement("span");
    catEl.textContent = item.category || "Custom";
    const actions = document.createElement("span");
    actions.className = "snippet-item-actions";
    const insBtn = document.createElement("button");
    insBtn.type = "button";
    insBtn.className = "btn btn-xs btn-outline-subtle";
    insBtn.textContent = "Insert";
    insBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      insertTextIntoActiveEditor(item.code);
      closeSnippetsModal();
    });
    actions.appendChild(insBtn);
    bottom.append(catEl, actions);

    card.append(top, bottom);
    card.addEventListener("click", () => selectSnippetForEdit(item));
    elements.snippetsList.appendChild(card);
  });
}

async function openSnippetsModal() {
  if (!elements.snippetsModal) return;
  _snippetsOpenerEl = document.activeElement;
  elements.snippetsModal.style.display = "flex";
  refreshIcons();
  await loadCustomSnippets();
  if (!_activeSnippetEditId) resetSnippetForm();
  else renderSnippetsModalList();
  if (elements.snippetTitleInput) elements.snippetTitleInput.focus();
}

function closeSnippetsModal() {
  if (!elements.snippetsModal) return;
  elements.snippetsModal.style.display = "none";
  if (_snippetsOpenerEl && typeof _snippetsOpenerEl.focus === "function") {
    try { _snippetsOpenerEl.focus(); } catch (e) {}
  }
  _snippetsOpenerEl = null;
}

async function saveSnippetFromModal() {
  const title = ((elements.snippetTitleInput && elements.snippetTitleInput.value) || "").trim();
  const lang = (elements.snippetLangSelect && elements.snippetLangSelect.value) || "cpp";
  const category = ((elements.snippetCategoryInput && elements.snippetCategoryInput.value) || "Custom").trim() || "Custom";
  const code = (elements.snippetCodeEditor && elements.snippetCodeEditor.value) || "";
  if (elements.btnSaveSnippet) elements.btnSaveSnippet.disabled = true;
  setSnippetsModalStatus("Saving snippet...");
  try {
    const isUpdate = Boolean(_activeSnippetEditId);
    const url = isUpdate ? `/api/snippets/${encodeURIComponent(_activeSnippetEditId)}` : "/api/snippets";
    const res = await fetch(url, {
      method: isUpdate ? "PUT" : "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ title, lang, category, code }),
    });
    const data = await res.json();
    if (!res.ok) {
      setSnippetsModalStatus(data.detail || `Failed to save snippet (HTTP ${res.status}).`, "error");
      return;
    }
    _activeSnippetEditId = data.id;
    if (elements.btnDeleteSnippet) elements.btnDeleteSnippet.style.display = "inline-flex";
    await loadCustomSnippets();
    setSnippetsModalStatus(isUpdate ? "Snippet updated." : "Snippet saved to your library.", "success");
  } catch (err) {
    setSnippetsModalStatus(`Failed to save snippet: ${err.message}`, "error");
  } finally {
    if (elements.btnSaveSnippet) elements.btnSaveSnippet.disabled = false;
  }
}

async function deleteActiveSnippet() {
  if (!_activeSnippetEditId) return;
  try {
    const res = await fetch(`/api/snippets/${encodeURIComponent(_activeSnippetEditId)}`, { method: "DELETE" });
    if (!res.ok) {
      const data = await res.json().catch(() => ({}));
      setSnippetsModalStatus(data.detail || `Delete failed (HTTP ${res.status}).`, "error");
      return;
    }
    await loadCustomSnippets();
    resetSnippetForm();
    setSnippetsModalStatus("Snippet deleted.", "success");
  } catch (err) {
    setSnippetsModalStatus(`Delete failed: ${err.message}`, "error");
  }
}

function exportCustomSnippetsJson() {
  const payload = (state.customSnippets || []).map((s) => ({
    title: s.title,
    lang: s.lang,
    category: s.category || "Custom",
    code: s.code,
  }));
  const blob = new Blob([JSON.stringify(payload, null, 2)], { type: "application/json" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = "local-cp-judge-snippets.json";
  a.click();
  URL.revokeObjectURL(a.href);
  setSnippetsModalStatus(`Exported ${payload.length} snippet(s).`, "success");
}

async function importCustomSnippetsJson(file) {
  if (!file) return;
  try {
    const parsed = JSON.parse(await file.text());
    if (!Array.isArray(parsed)) throw new Error("Expected a JSON array of snippets.");
    let imported = 0;
    for (const item of parsed.slice(0, _snippetsMaxCount)) {
      if (!item || typeof item !== "object") continue;
      const res = await fetch("/api/snippets", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title: String(item.title || "").trim(),
          lang: String(item.lang || "cpp").trim().toLowerCase(),
          category: String(item.category || "Imported").trim(),
          code: String(item.code || ""),
        }),
      });
      if (res.ok) imported++;
    }
    await loadCustomSnippets();
    setSnippetsModalStatus(`Imported ${imported} snippet(s).`, imported > 0 ? "success" : "error");
  } catch (err) {
    setSnippetsModalStatus(`Import failed: ${err.message}`, "error");
  }
}

function detectVisualizerCategory() {
  const text = [
    state.contestMeta ? state.contestMeta.title : "",
    state.activeProblem ? state.activeProblem.name : "",
    state.activeProblem && Array.isArray(state.activeProblem.tags) ? state.activeProblem.tags.join(" ") : "",
  ].join(" ").toLowerCase();
  if (/graph|bfs|dfs|dijkstra|tree|network|shortest|path|reshare|loop|bell/.test(text)) return "graph";
  if (/dp|dynamic|knapsack|coin|subsequence|vacation|alphacode|stone|sep/.test(text)) return "dp";
  return "recursion";
}

function setVisualizerCategory(tab) {
  const clean = tab === "dp" || tab === "graph" ? tab : "recursion";
  state.activeVisualizerTab = clean;
  if (elements.vizTabBtns) {
    elements.vizTabBtns.forEach((b) => b.classList.toggle("active", b.dataset.vizTab === clean));
  }
  if (elements.visualizerIframe) {
    elements.visualizerIframe.src = `/visualizer?tab=${clean}`;
  }
}

function openVisualizerModal(tabOverride = null) {
  if (!elements.visualizerModal) return;
  const tab = tabOverride || detectVisualizerCategory();
  setVisualizerCategory(tab);
  elements.visualizerModal.style.display = "flex";
  refreshIcons();
}

function exportSolvedArchive() {
  window.location.href = state.authUser
    ? "/api/export/solved-zip"
    : `/api/export/solved-zip?session_id=${encodeURIComponent(SESSION_ID)}`;
}

let _cmdItems = [];
let _cmdActiveIdx = 0;

function openCommandPalette() {
  if (!elements.commandPaletteModal || !elements.cmdPaletteInput) return;
  elements.commandPaletteModal.style.display = "flex";
  elements.cmdPaletteInput.value = "";
  _cmdActiveIdx = 0;
  renderCommandPaletteResults("");
  refreshIcons();
  setTimeout(() => elements.cmdPaletteInput.focus(), 10);
}

function closeCommandPalette() {
  if (elements.commandPaletteModal) {
    elements.commandPaletteModal.style.display = "none";
  }
}

function buildCommandPaletteItems(query) {
  const q = (query || "").trim().toLowerCase();
  const items = [
    { type: "action", badge: "RUN", title: "Run Sample Test Cases", meta: "Ctrl + '", run: () => startJudging("sample") },
    { type: "action", badge: "SUB", title: "Submit / Judge All Test Cases", meta: "Ctrl + Enter", run: () => startJudging("all") },
    { type: "action", badge: "MODE", title: `Switch to ${state.timer.mode === "contest" ? "Practice" : "Virtual Contest"} Mode`, meta: "Mode Toggle", run: () => switchTimerMode() },
    { type: "action", badge: "ROUND", title: "Open Virtual Contest Standings & Timer", meta: "Standings", run: () => openTimerBreakdownModal() },
    { type: "action", badge: "VIZ", title: "Open AlgoLens DSA Visualizer (Graphs / DP / Recursion)", meta: "Visualizer", run: () => openVisualizerModal() },
    { type: "action", badge: "LIST", title: "Open Contest Completion Checklist", meta: "Checklist", run: () => openChecklistModalTab("all") },
    { type: "action", badge: "STAT", title: "Open Topic & SM-2 Analytics", meta: "Analytics", run: () => openChecklistModalTab("analytics") },
    { type: "action", badge: "CODE", title: "Manage Custom Snippets…", meta: "Snippets", run: () => openSnippetsModal() },
    { type: "action", badge: "MOCK", title: "Generate Fresh 4-Question Mock Quiz", meta: "Mock Quiz", run: () => generateNewMockQuiz() },
    { type: "action", badge: "ZIP", title: "Export All Solved Solutions (.zip)", meta: "Backup", run: () => exportSolvedArchive() },
  ];

  (state.contests || []).forEach((c) => {
    (c.problems || []).forEach((p) => {
      const ratingStr = p.rating ? `${p.rating}` : "";
      const tagsStr = Array.isArray(p.tags) ? p.tags.join(" ") : "";
      const searchBlob = `${c.title} ${c.contest_id} ${p.short_name} ${p.name} ${ratingStr} ${tagsStr}`.toLowerCase();
      if (!q || searchBlob.includes(q)) {
        items.push({
          type: "problem",
          badge: `${p.short_name}`,
          title: `${p.name}`,
          meta: `${c.title}${p.rating ? ` · ${p.rating}` : ""}`,
          run: async () => {
            if (state.activeContestId !== c.contest_id) {
              await selectContest(c.contest_id, p.problem_id);
            } else {
              await selectProblem(p.problem_id);
            }
          },
        });
      }
    });
  });

  const filtered = q
    ? items.filter((it) => it.type === "problem" || `${it.badge} ${it.title} ${it.meta}`.toLowerCase().includes(q))
    : items;
  return filtered.slice(0, 40);
}

function renderCommandPaletteResults(query) {
  if (!elements.cmdPaletteResults) return;
  _cmdItems = buildCommandPaletteItems(query);
  if (_cmdActiveIdx >= _cmdItems.length) _cmdActiveIdx = Math.max(0, _cmdItems.length - 1);
  elements.cmdPaletteResults.innerHTML = "";

  if (_cmdItems.length === 0) {
    elements.cmdPaletteResults.innerHTML = '<div style="padding:18px;text-align:center;color:var(--text-muted);font-size:13px;">No matching problems or commands.</div>';
    return;
  }

  _cmdItems.forEach((item, idx) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `cmd-item${idx === _cmdActiveIdx ? " active" : ""}`;
    btn.innerHTML = `
      <div class="cmd-item-left">
        <span class="cmd-item-badge${item.type === "action" ? " is-action" : ""}">${escapeHtml(item.badge)}</span>
        <span class="cmd-item-title">${escapeHtml(item.title)}</span>
      </div>
      <span class="cmd-item-meta">${escapeHtml(item.meta)}</span>
    `;
    btn.addEventListener("click", async () => {
      closeCommandPalette();
      await item.run();
    });
    elements.cmdPaletteResults.appendChild(btn);
  });
}

async function runStressVsOriginal() {
  setConsoleView("stress");
  if (elements.stressRefSelect) {
    const acceptedOpt = Array.from(elements.stressRefSelect.options).find((o) =>
      o.value && o.value.startsWith("submissions/accepted/")
    );
    if (acceptedOpt) {
      elements.stressRefSelect.value = acceptedOpt.value;
    }
  }
  await runStressTest();
}

// =====================================================================
// Event Listeners & Initialization
// =====================================================================

function initEventListeners() {
  // Contest select
  elements.contestSelect.addEventListener("change", (e) => {
    if (e.target.value) {
      selectContest(e.target.value);
    }
  });

  if (elements.btnMockQuiz) {
    elements.btnMockQuiz.addEventListener("click", generateNewMockQuiz);
  }
  if (elements.btnContestChecklist) {
    elements.btnContestChecklist.addEventListener("click", openContestChecklistModal);
  }
  if (elements.btnBannerChecklist) {
    elements.btnBannerChecklist.addEventListener("click", openContestChecklistModal);
  }
  if (elements.btnCloseChecklistModal && elements.contestChecklistModal) {
    elements.btnCloseChecklistModal.addEventListener("click", () => {
      elements.contestChecklistModal.style.display = "none";
    });
    elements.contestChecklistModal.addEventListener("click", (e) => {
      if (e.target === elements.contestChecklistModal) {
        elements.contestChecklistModal.style.display = "none";
      }
    });
  }
  if (elements.btnCloseChecklistDone && elements.contestChecklistModal) {
    elements.btnCloseChecklistDone.addEventListener("click", () => {
      elements.contestChecklistModal.style.display = "none";
    });
  }
  document.querySelectorAll(".checklist-filter-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.checklistFilter = btn.dataset.checklistFilter || "all";
      document.querySelectorAll(".checklist-filter-btn").forEach((b) => {
        const isAct = b === btn;
        b.classList.toggle("active", isAct);
        b.setAttribute("aria-selected", isAct ? "true" : "false");
      });
      renderContestChecklistModal();
    });
  });

  // Quick SM-2 confidence rating buttons on Verdict Banner
  if (elements.lcBannerReviewStrip) {
    elements.lcBannerReviewStrip.querySelectorAll(".review-rate-pill[data-review-quality]").forEach((btn) => {
      btn.addEventListener("click", () => {
        if (!state.activeContestId || !state.activeProblemId) return;
        rateProblemForReview(
          state.activeContestId,
          state.activeProblemId,
          Number(btn.dataset.reviewQuality || 4)
        );
      });
    });
  }

  // Output compare mode selector & Custom Checker modal controls
  if (elements.compareModeSelect) {
    elements.compareModeSelect.addEventListener("change", (e) => {
      if (!state.activeContestId || !state.activeProblemId) return;
      const key = getReviewKey(state.activeContestId, state.activeProblemId);
      const val = e.target.value || "auto";
      state.compareModeByProblem[key] = val;
      syncCompareModeControl();
      scheduleUserStateSave(250);
    });
  }
  if (elements.btnOpenChecker) {
    elements.btnOpenChecker.addEventListener("click", openCheckerModal);
  }
  if (elements.btnCloseCheckerModal) {
    elements.btnCloseCheckerModal.addEventListener("click", closeCheckerModal);
  }
  if (elements.btnCloseCheckerCancel) {
    elements.btnCloseCheckerCancel.addEventListener("click", closeCheckerModal);
  }
  if (elements.checkerModal) {
    elements.checkerModal.addEventListener("click", (e) => {
      if (e.target === elements.checkerModal) closeCheckerModal();
    });
  }
  if (elements.btnInsertCheckerStarter) {
    elements.btnInsertCheckerStarter.addEventListener("click", () => {
      if (!elements.checkerCodeEditor) return;
      const mode = (elements.checkerModeSelect && elements.checkerModeSelect.value) || "checker";
      const lang = (elements.checkerLangSelect && elements.checkerLangSelect.value) || "python";
      const conv = (elements.checkerConventionSelect && elements.checkerConventionSelect.value) || "standard";
      elements.checkerCodeEditor.value = mode === "interactive"
        ? getInteractorStarterCode(lang, conv)
        : getCheckerStarterCode(lang, conv);
      const saveLabel = mode === "interactive" ? "Save Interactor" : "Save Checker";
      setCheckerModalStatus(`Inserted starter template. Edit logic and click ${saveLabel}.`, "success");
    });
  }
  if (elements.checkerModeSelect) {
    elements.checkerModeSelect.addEventListener("change", async () => {
      const mode = elements.checkerModeSelect.value || "checker";
      syncCheckerModalModeUI(mode);
      if (state.activeContestId && state.activeProblemId) {
        try {
          const res = await fetch(
            `/api/problems/${encodeURIComponent(state.activeContestId)}/${encodeURIComponent(state.activeProblemId)}/checker?mode=${encodeURIComponent(mode)}`
          );
          if (res.ok) {
            const data = await res.json();
            if (elements.checkerCodeEditor) elements.checkerCodeEditor.value = data.code || "";
            if (elements.checkerEnabledToggle) elements.checkerEnabledToggle.checked = Boolean(data.enabled);
          }
        } catch (e) {}
      }
      setCheckerModalStatus("");
    });
  }
  if (elements.btnLoadBundledChecker) {
    elements.btnLoadBundledChecker.addEventListener("click", () => {
      const cfg = state.activeCheckerConfig;
      const files = cfg && Array.isArray(cfg.bundled_files) ? cfg.bundled_files : [];
      const idx = elements.checkerBundledSelect ? Number(elements.checkerBundledSelect.value || 0) : 0;
      const picked = files[idx];
      if (!picked || !elements.checkerCodeEditor) return;
      if (picked.lang && ["python", "cpp", "java"].includes(picked.lang) && elements.checkerLangSelect) {
        elements.checkerLangSelect.value = picked.lang;
      }
      elements.checkerCodeEditor.value = picked.code || "";
      setCheckerModalStatus(`Copied ${picked.filename} into editor. Review carefully before saving.`, "success");
    });
  }
  if (elements.btnSaveChecker) {
    elements.btnSaveChecker.addEventListener("click", saveCheckerFromModal);
  }
  if (elements.checklistSearchInput) {
    elements.checklistSearchInput.addEventListener("input", (e) => {
      state.checklistSearch = e.target.value || "";
      renderContestChecklistModal();
    });
  }

  // Linked CP Practice Folders Modal
  if (elements.btnPracticeFolders) {
    elements.btnPracticeFolders.addEventListener("click", openPracticeFoldersModal);
  }
  if (elements.btnClosePracticeModal && elements.practiceFoldersModal) {
    elements.btnClosePracticeModal.addEventListener("click", closePracticeFoldersModal);
    elements.practiceFoldersModal.addEventListener("click", (e) => {
      if (e.target === elements.practiceFoldersModal) {
        closePracticeFoldersModal();
      }
    });
  }
  if (elements.btnClosePracticeDone && elements.practiceFoldersModal) {
    elements.btnClosePracticeDone.addEventListener("click", closePracticeFoldersModal);
  }
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && elements.practiceFoldersModal && elements.practiceFoldersModal.style.display === "flex") {
      closePracticeFoldersModal();
    }
    if (e.key === "Escape" && elements.checkerModal && elements.checkerModal.style.display === "flex") {
      closeCheckerModal();
    }
  });
  if (elements.btnDismissOnboarding && elements.practiceOnboardingCard) {
    elements.btnDismissOnboarding.addEventListener("click", () => {
      try {
        localStorage.setItem("localcp_onboarding_dismissed", "1");
      } catch (e) {}
      elements.practiceOnboardingCard.style.display = "none";
    });
  }
  if (elements.btnOnboardingCheckToolchains && elements.toolchainModal) {
    elements.btnOnboardingCheckToolchains.addEventListener("click", () => {
      elements.toolchainModal.style.display = "flex";
      fetchToolchainStatus();
    });
  }
  if (elements.btnLinkPracticeFolder) {
    elements.btnLinkPracticeFolder.addEventListener("click", linkPracticeFolderFromInput);
  }
  if (elements.practiceFolderInput) {
    elements.practiceFolderInput.addEventListener("keydown", (e) => {
      if (e.key === "Enter") linkPracticeFolderFromInput();
    });
  }
  if (elements.btnRescanPracticeFolders) {
    elements.btnRescanPracticeFolders.addEventListener("click", rescanPracticeFolders);
  }
  if (elements.btnEnrichCfMetadata) {
    elements.btnEnrichCfMetadata.addEventListener("click", enrichPracticeCfMetadata);
  }
  if (elements.btnFetchAllCses) {
    elements.btnFetchAllCses.addEventListener("click", fetchAllCsesStatements);
  }
  if (elements.btnSyncCfVerdicts) {
    elements.btnSyncCfVerdicts.addEventListener("click", () => syncCfVerdicts(null, false));
  }
  if (elements.cfHandleInput) {
    elements.cfHandleInput.addEventListener("keydown", (e) => {
      if (e.key === "Enter") syncCfVerdicts(null, false);
    });
  }

  // Import Statement & Bookmarklet Modal
  if (elements.btnOpenImporter) {
    elements.btnOpenImporter.addEventListener("click", openImportStatementModal);
  }
  if (elements.btnCloseImportModal && elements.importStatementModal) {
    elements.btnCloseImportModal.addEventListener("click", () => {
      elements.importStatementModal.style.display = "none";
    });
    elements.importStatementModal.addEventListener("click", (e) => {
      if (e.target === elements.importStatementModal) {
        elements.importStatementModal.style.display = "none";
      }
    });
  }
  if (elements.btnCloseImportCancel && elements.importStatementModal) {
    elements.btnCloseImportCancel.addEventListener("click", () => {
      elements.importStatementModal.style.display = "none";
    });
  }
  if (elements.btnSaveImportedStatement) {
    elements.btnSaveImportedStatement.addEventListener("click", saveImportedStatement);
  }
  if (elements.btnCopyBookmarklet) {
    elements.btnCopyBookmarklet.addEventListener("click", async () => {
      const href = buildImportBookmarkletHref();
      try {
        await navigator.clipboard.writeText(href);
        setImportModalStatus("Bookmarklet URL copied! Create a bookmark and paste it into the URL field.");
      } catch (err) {
        setImportModalStatus("Could not access clipboard — drag 'Send to Local CP Judge' directly to your bookmarks bar.");
      }
    });
  }
  if (elements.btnOpenCurrentExt) {
    elements.btnOpenCurrentExt.addEventListener("click", () => {
      if (state.activeProblem && state.activeProblem.external_url) {
        window.open(state.activeProblem.external_url, "_blank", "noopener");
      }
    });
  }

  // Practice Submit Follow-Up Actions & Always-Available Editor Copy & Submit
  if (elements.btnSubmitExternal) {
    elements.btnSubmitExternal.addEventListener("click", submitPracticeOnExternalJudge);
  }
  if (elements.btnCopySubmitExt) {
    elements.btnCopySubmitExt.addEventListener("click", submitPracticeOnExternalJudge);
  }
  if (elements.snippetSelect) {
    elements.snippetSelect.addEventListener("change", (e) => {
      const key = e.target.value;
      if (key) {
        insertCpSnippet(key);
        e.target.value = "";
      }
    });
  }
  if (elements.btnCloseSnippetsModal) elements.btnCloseSnippetsModal.addEventListener("click", closeSnippetsModal);
  if (elements.btnCloseSnippetsDone) elements.btnCloseSnippetsDone.addEventListener("click", closeSnippetsModal);
  if (elements.snippetsModal) {
    elements.snippetsModal.addEventListener("click", (e) => {
      if (e.target === elements.snippetsModal) closeSnippetsModal();
    });
  }
  if (elements.btnNewSnippet) elements.btnNewSnippet.addEventListener("click", resetSnippetForm);
  if (elements.btnSaveSnippet) elements.btnSaveSnippet.addEventListener("click", saveSnippetFromModal);
  if (elements.btnDeleteSnippet) elements.btnDeleteSnippet.addEventListener("click", deleteActiveSnippet);
  if (elements.btnInsertSnippetModal) {
    elements.btnInsertSnippetModal.addEventListener("click", () => {
      const code = (elements.snippetCodeEditor && elements.snippetCodeEditor.value) || "";
      if (!code.trim()) {
        setSnippetsModalStatus("Nothing to insert yet.", "error");
        return;
      }
      insertTextIntoActiveEditor(code);
      closeSnippetsModal();
    });
  }
  if (elements.snippetsSearchInput) {
    elements.snippetsSearchInput.addEventListener("input", renderSnippetsModalList);
  }
  if (elements.snippetsModal) {
    elements.snippetsModal.querySelectorAll(".snippet-filter-pill").forEach((pill) => {
      pill.addEventListener("click", () => {
        _snippetsFilterLang = pill.getAttribute("data-lang") || "all";
        elements.snippetsModal.querySelectorAll(".snippet-filter-pill").forEach((p) => p.classList.toggle("active", p === pill));
        renderSnippetsModalList();
      });
    });
  }
  if (elements.btnExportSnippets) elements.btnExportSnippets.addEventListener("click", exportCustomSnippetsJson);
  if (elements.btnImportSnippets && elements.snippetsImportFile) {
    elements.btnImportSnippets.addEventListener("click", () => elements.snippetsImportFile.click());
    elements.snippetsImportFile.addEventListener("change", (e) => {
      const file = e.target.files && e.target.files[0];
      if (file) importCustomSnippetsJson(file);
      e.target.value = "";
    });
  }
  if (elements.btnExportSolved) {
    elements.btnExportSolved.addEventListener("click", exportSolvedArchive);
  }
  if (elements.btnOpenVisualizer) {
    elements.btnOpenVisualizer.addEventListener("click", () => openVisualizerModal());
  }
  if (elements.btnCloseVisualizerModal && elements.visualizerModal) {
    elements.btnCloseVisualizerModal.addEventListener("click", () => {
      elements.visualizerModal.style.display = "none";
    });
    elements.visualizerModal.addEventListener("click", (e) => {
      if (e.target === elements.visualizerModal) {
        elements.visualizerModal.style.display = "none";
      }
    });
  }
  if (elements.btnOpenVisualizerTab) {
    elements.btnOpenVisualizerTab.addEventListener("click", () => {
      const tab = state.activeVisualizerTab || detectVisualizerCategory();
      window.open(`/visualizer?tab=${tab}`, "_blank", "noopener");
    });
  }
  if (elements.vizTabBtns && elements.vizTabBtns.length > 0) {
    elements.vizTabBtns.forEach((btn) => {
      btn.addEventListener("click", () => setVisualizerCategory(btn.dataset.vizTab || "recursion"));
    });
  }
  if (elements.btnCommandPalette) {
    elements.btnCommandPalette.addEventListener("click", openCommandPalette);
  }
  if (elements.commandPaletteModal) {
    elements.commandPaletteModal.addEventListener("click", (e) => {
      if (e.target === elements.commandPaletteModal) closeCommandPalette();
    });
  }
  if (elements.cmdPaletteInput) {
    elements.cmdPaletteInput.addEventListener("input", (e) => {
      _cmdActiveIdx = 0;
      renderCommandPaletteResults(e.target.value);
    });
    elements.cmdPaletteInput.addEventListener("keydown", async (e) => {
      if (e.key === "Escape") {
        e.preventDefault();
        closeCommandPalette();
      } else if (e.key === "ArrowDown") {
        e.preventDefault();
        if (_cmdItems.length > 0) {
          _cmdActiveIdx = (_cmdActiveIdx + 1) % _cmdItems.length;
          renderCommandPaletteResults(elements.cmdPaletteInput.value);
        }
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        if (_cmdItems.length > 0) {
          _cmdActiveIdx = (_cmdActiveIdx - 1 + _cmdItems.length) % _cmdItems.length;
          renderCommandPaletteResults(elements.cmdPaletteInput.value);
        }
      } else if (e.key === "Enter") {
        e.preventDefault();
        const picked = _cmdItems[_cmdActiveIdx];
        if (picked) {
          closeCommandPalette();
          await picked.run();
        }
      }
    });
  }
  window.addEventListener("focus", () => {
    const ts = state._pendingCfVerifyAt;
    if (!ts || !state.cfHandle) return;
    const elapsed = Date.now() - ts;
    if (elapsed >= 6000 && elapsed <= 180000) {
      state._pendingCfVerifyAt = 0;
      syncCfVerdicts(state.cfHandle, true);
    } else if (elapsed > 180000) {
      state._pendingCfVerifyAt = 0;
    }
  });
  if (elements.btnVerifyCfVerdict) {
    elements.btnVerifyCfVerdict.addEventListener("click", () => syncCfVerdicts(null, true));
  }
  if (elements.btnStressVsOriginal) {
    elements.btnStressVsOriginal.addEventListener("click", runStressVsOriginal);
  }

  // Listen for postMessage strictly from the embedded statement iframe
  window.addEventListener("message", async (evt) => {
    if (!evt || !evt.data) return;
    if (!elements.pdfViewer || evt.source !== elements.pdfViewer.contentWindow) return;
    if (evt.data.type === "practice_problem_updated") {
      const targetProbId = evt.data.problemId || state.activeProblemId;
      await loadContestsList(state.activeContestId);
      if (state.activeContestId && targetProbId) {
        await selectContest(state.activeContestId, targetProbId);
      }
    } else if (evt.data.type === "fetch_practice_statement") {
      const cid = String(evt.data.contestId || state.activeContestId || "");
      const pid = String(evt.data.problemId || state.activeProblemId || "");
      if (!cid || !pid) return;
      try {
        const res = await fetch(`/api/problems/${encodeURIComponent(cid)}/${encodeURIComponent(pid)}/fetch-statement`, {
          method: "POST",
        });
        const data = await res.json();
        if (data && (data.enriched_metadata || data.statement_fetched)) {
          await loadContestsList(state.activeContestId);
          await selectContest(cid, pid);
        } else if (data && data.message) {
          alert(data.message);
        }
      } catch (err) {
        console.warn("Statement fetch error:", err);
      }
    } else if (evt.data.type === "open_practice_importer") {
      openImportStatementModal();
    } else if (evt.data.type === "submit_practice_external") {
      submitPracticeOnExternalJudge();
    }
  });

  // Archive Upload
  elements.btnUpload.addEventListener("click", () => {
    elements.uploadInput.click();
  });

  elements.uploadInput.addEventListener("change", async (e) => {
    const file = e.target.files[0];
    if (file) {
      await uploadZipFile(file);
    }
  });

  // Open Statement external (opens Codeforces/CSES problem URL for practice problems when available)
  elements.btnOpenPdfExt.addEventListener("click", () => {
    if (state.activeProblem && state.activeProblem.is_practice && state.activeProblem.external_url) {
      window.open(state.activeProblem.external_url, "_blank", "noopener");
      return;
    }
    if (state.activeContestId && state.activeProblemId) {
      window.open(getActiveStatementUrl(), "_blank");
    }
  });

  // Toggle Dark Markdown vs Original PDF statement
  if (elements.btnTogglePdf) {
    elements.btnTogglePdf.addEventListener("click", () => {
      if (!state.activeProblem || !state.activeProblem.has_pdf) return;
      state.statementFormat = state.statementFormat === "pdf" ? "auto" : "pdf";
      updateStatementViewer();
    });
  }

  // Drag and drop code file onto editor pane (ignore internal pane layout drags)
  const editorDropzone = document.getElementById("editor-dropzone");
  if (elements.paneEditor) {
    elements.paneEditor.addEventListener("dragover", (e) => {
      if (!e.dataTransfer || !e.dataTransfer.types || !e.dataTransfer.types.includes("Files")) return;
      e.preventDefault();
      if (editorDropzone) editorDropzone.classList.add("active");
    });
    elements.paneEditor.addEventListener("dragleave", (e) => {
      if (e.relatedTarget && elements.paneEditor.contains(e.relatedTarget)) return;
      if (editorDropzone) editorDropzone.classList.remove("active");
    });
    elements.paneEditor.addEventListener("drop", async (e) => {
      if (editorDropzone) editorDropzone.classList.remove("active");
      const files = e.dataTransfer && e.dataTransfer.files;
      if (!files || files.length === 0) return;
      e.preventDefault();
      const file = files[0];

      if (file.name.endsWith(".zip")) {
        await uploadZipFile(file);
        return;
      }

      const ext = "." + file.name.split(".").pop().toLowerCase();
      let lang = state.activeLang;
      if ([".py"].includes(ext)) lang = "python";
      else if ([".java"].includes(ext)) lang = "java";
      else if ([".cpp", ".cc", ".cxx"].includes(ext)) lang = "cpp";

      const reader = new FileReader();
      reader.onload = async (evt) => {
        const code = evt.target.result;
        if (lang !== state.activeLang) {
          if (elements.langSelect) {
            elements.langSelect.value = lang;
          }
          state.activeLang = lang;
        }
        setEditorCode(code, lang);
        await saveCodeToDisk();
        elements.saveIndicator.textContent = `Loaded ${file.name}!`;
        setTimeout(() => setDirty(false), 2500);
      };
      reader.readAsText(file);
    });
  }

  // Drag and drop custom input file (.in) onto custom input textarea
  if (elements.customStdinInput) {
    elements.customStdinInput.addEventListener("dragover", (e) => e.preventDefault());
    elements.customStdinInput.addEventListener("drop", (e) => {
      e.preventDefault();
      const files = e.dataTransfer.files;
      if (!files || files.length === 0) return;
      const file = files[0];
      const reader = new FileReader();
      reader.onload = (evt) => {
        elements.customStdinInput.value = evt.target.result;
      };
      reader.readAsText(file);
    });
  }

  // Global drag and drop for contest zip archives
  const globalDropzone = document.getElementById("global-dropzone");
  window.addEventListener("dragenter", (e) => {
    if (e.dataTransfer && e.dataTransfer.types.includes("Files")) {
      const items = e.dataTransfer.items;
      let hasZip = false;
      if (items) {
        for (let i = 0; i < items.length; i++) {
          if (items[i].kind === "file") {
            hasZip = true;
            break;
          }
        }
      }
      if (hasZip && globalDropzone && !elements.paneEditor.contains(e.target) && (!elements.paneSidebar || !elements.paneSidebar.contains(e.target))) {
        globalDropzone.classList.add("active");
      }
    }
  });
  window.addEventListener("dragover", (e) => {
    e.preventDefault();
  });
  window.addEventListener("dragleave", (e) => {
    if (e.clientX <= 0 || e.clientY <= 0 || e.clientX >= window.innerWidth || e.clientY >= window.innerHeight) {
      if (globalDropzone) globalDropzone.classList.remove("active");
    }
  });
  window.addEventListener("drop", async (e) => {
    if (globalDropzone) globalDropzone.classList.remove("active");
    if (elements.paneEditor.contains(e.target) || (elements.paneSidebar && elements.paneSidebar.contains(e.target))) return;
    e.preventDefault();
    const files = e.dataTransfer.files;
    if (files && files.length > 0 && files[0].name.endsWith(".zip")) {
      await uploadZipFile(files[0]);
    }
  });

  // Programming Language Dropdown
  if (elements.langSelect) {
    elements.langSelect.addEventListener("change", async (e) => {
      state.activeLang = normalizeSupportedLang(e.target.value);
      state.activeRefPath = null;
      elements.refSubmissionSelect.value = "";
      updateRestoreOriginalButton();
      renderSnippetSelectMenu();
      scheduleUserStateSave(500);
      await loadActiveCode(true);
    });
  }

  if (elements.btnResetBlank) {
    elements.btnResetBlank.addEventListener("click", () => resetWorkspaceCode("blank"));
  }
  if (elements.btnRestoreOriginal) {
    elements.btnRestoreOriginal.addEventListener("click", () => resetWorkspaceCode("original"));
  }

  // Reference Submissions Select
  elements.refSubmissionSelect.addEventListener("change", async (e) => {
    const val = e.target.value;
    state.activeRefPath = val || null;
    await loadActiveCode(true);
  });

  // Return to workspace from reference mode
  elements.btnReturnWorkspace.addEventListener("click", async () => {
    state.activeRefPath = null;
    elements.refSubmissionSelect.value = "";
    await loadActiveCode(true);
  });

  // Copy reference code into user workspace
  elements.btnCopyToWorkspace.addEventListener("click", async () => {
    if (!confirm("Copy this reference code into your workspace file? This will overwrite your current file.")) {
      return;
    }
    const refCode = getEditorCode();
    state.activeRefPath = null;
    elements.refSubmissionSelect.value = "";
    await loadActiveCode(true);
    setEditorCode(refCode);
    await saveCodeToDisk();
  });

  // Copy file path (copies full OS path from dataset, shows truncated breadcrumb in UI)
  elements.btnCopyPath.addEventListener("click", () => {
    const pathText = elements.filePathDisplay.dataset.fullPath || elements.filePathDisplay.textContent;
    if (pathText) {
      navigator.clipboard.writeText(pathText);
      elements.saveIndicator.textContent = "Path Copied!";
      setTimeout(() => setDirty(state.isDirty), 1500);
    }
  });

  // Header Problem Selector & Prev/Next Question Navigation
  if (elements.problemSelect) {
    elements.problemSelect.addEventListener("change", (e) => {
      if (e.target.value) {
        selectProblem(e.target.value);
      }
    });
  }
  if (elements.btnPrevProblem) {
    elements.btnPrevProblem.addEventListener("click", () => navigateProblem(-1));
  }
  if (elements.btnNextProblem) {
    elements.btnNextProblem.addEventListener("click", () => navigateProblem(1));
  }

  // Open in VS Code
  elements.btnOpenVscode.addEventListener("click", async () => {
    if (!state.activeContestId || !state.activeProblemId) return;
    try {
      await fetch(`/api/problems/${state.activeContestId}/${state.activeProblemId}/open-external`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ target: "vscode", lang: state.activeLang }),
      });
    } catch (err) {
      console.error(err);
    }
  });

  // Open in Explorer
  elements.btnOpenExplorer.addEventListener("click", async () => {
    if (!state.activeContestId || !state.activeProblemId) return;
    try {
      await fetch(`/api/problems/${state.activeContestId}/${state.activeProblemId}/open-external`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ target: "explorer", lang: state.activeLang }),
      });
    } catch (err) {
      console.error(err);
    }
  });

  // Save button
  elements.btnSaveCode.addEventListener("click", saveCodeToDisk);

  // Auto-sync toggle
  elements.chkAutoSync.addEventListener("change", (e) => {
    state.autoSync = e.target.checked;
  });

  // Judge Actions (both Center Topbar & Bottom Footer)
  elements.btnRunSamples.addEventListener("click", () => startJudging("sample"));
  elements.btnJudgeAll.addEventListener("click", () => startJudging("all"));
  elements.btnStopJudge.addEventListener("click", stopJudging);
  if (elements.btnTopRun) {
    elements.btnTopRun.addEventListener("click", () => startJudging("sample"));
  }
  if (elements.btnTopSubmit) {
    elements.btnTopSubmit.addEventListener("click", () => startJudging("all"));
  }
  if (elements.btnTopStop) {
    elements.btnTopStop.addEventListener("click", stopJudging);
  }

  // Console toggle & collapse
  if (elements.btnToggleConsole) {
    elements.btnToggleConsole.addEventListener("click", () => toggleConsole());
  }
  if (elements.btnMinimizeConsole) {
    elements.btnMinimizeConsole.addEventListener("click", () => toggleConsole(false));
  }

  // Sidebar Toggle (VS Code Style)
  if (elements.btnToggleSidebar) {
    elements.btnToggleSidebar.addEventListener("click", () => toggleSidebar());
  }
  if (elements.btnCollapseSidebar) {
    elements.btnCollapseSidebar.addEventListener("click", () => toggleSidebar(false));
  }

  // Left Pane Tabs (Description | Submissions | Solution) & Official Solution Actions
  if (elements.leftPaneTabs) {
    elements.leftPaneTabs.querySelectorAll(".left-tab").forEach((tab) => {
      tab.addEventListener("click", () => setLeftTab(tab.dataset.leftTab));
    });
  }
  if (elements.btnReviewOriginContest) {
    elements.btnReviewOriginContest.addEventListener("click", async () => {
      const p = state.activeProblem;
      if (!p || !p.source_contest_id) return;
      await selectContest(p.source_contest_id, p.source_problem_id || null);
    });
  }
  [elements.btnSolLangPython, elements.btnSolLangJava, elements.btnSolLangCpp].forEach((btn) => {
    if (!btn) return;
    btn.addEventListener("click", () => {
      const nextLang = normalizeSupportedLang(btn.dataset.solLang);
      state.solutionViewLang = nextLang;
      const cacheKey = `${state.activeContestId}/${state.activeProblemId}`;
      renderOfficialSolutionPanel(state.solutionsCache[cacheKey]);
    });
  });
  if (elements.solVariantSelect) {
    elements.solVariantSelect.addEventListener("change", (e) => {
      const lang = normalizeSupportedLang(state.solutionViewLang);
      state.solutionSelectedVariant[lang] = Number(e.target.value || 0);
      const cacheKey = `${state.activeContestId}/${state.activeProblemId}`;
      renderOfficialSolutionPanel(state.solutionsCache[cacheKey]);
    });
  }
  if (elements.btnCopyOfficialSolution) {
    elements.btnCopyOfficialSolution.addEventListener("click", () => {
      const cacheKey = `${state.activeContestId}/${state.activeProblemId}`;
      const item = getCurrentOfficialSolutionItem(state.solutionsCache[cacheKey]);
      if (!item || !item.code) return;
      navigator.clipboard.writeText(item.code);
      const lbl = elements.btnCopyOfficialSolution.querySelector("span");
      if (lbl) {
        lbl.textContent = "Copied!";
        setTimeout(() => { lbl.textContent = "Copy"; }, 1400);
      }
    });
  }
  if (elements.btnLoadOfficialSolution) {
    elements.btnLoadOfficialSolution.addEventListener("click", async () => {
      const cacheKey = `${state.activeContestId}/${state.activeProblemId}`;
      const item = getCurrentOfficialSolutionItem(state.solutionsCache[cacheKey]);
      if (!item || !item.code) return;
      const langLabel = item.lang === "cpp" ? "C++" : (item.lang === "java" ? "Java" : "Python");
      if (!confirm(`Load ${langLabel} solution (${item.filename}) into your workspace? This will overwrite your current code file.`)) {
        return;
      }
      if (item.lang !== state.activeLang) {
        if (elements.langSelect) elements.langSelect.value = item.lang;
        state.activeLang = item.lang;
      }
      state.activeRefPath = null;
      if (elements.refSubmissionSelect) elements.refSubmissionSelect.value = "";
      await loadActiveCode(true);
      setEditorCode(item.code, state.activeLang);
      await saveCodeToDisk();
    });
  }
  if (elements.btnClearSubHistory) {
    elements.btnClearSubHistory.addEventListener("click", async () => {
      const pKey = getProblemHistoryKey();
      if (!pKey) return;
      const cid = state.activeContestId;
      const pid = state.activeProblemId;
      delete state.submissionHistoryMap[pKey];
      state.activeSubmissionId = null;
      state.activeSubmissionEntry = null;
      saveSubmissionHistoryMap();
      renderSubmissionsHistory();
      try {
        await fetch(`/api/problems/${cid}/${pid}/history`, { method: "DELETE" });
      } catch (e) {}
    });
  }
  if (elements.btnOpenCeLeft) {
    elements.btnOpenCeLeft.addEventListener("click", () => {
      if (state.lastJudgeSuite === "sample") {
        const text = state.lastCompileError || (elements.lcCompileErrorText ? elements.lcCompileErrorText.textContent : "");
        openFullOutputModal("Compiler Diagnostics (Sample Run)", text);
      } else {
        openLeftSubmissions();
      }
    });
  }
  if (elements.btnOpenDiagLeft) {
    elements.btnOpenDiagLeft.addEventListener("click", () => {
      if (state.lastJudgeSuite === "sample") {
        const tc = state.activeTestcase;
        const text = tc
          ? (tc.stderr_preview || tc.diff_message || tc.actual_preview || "")
          : (elements.lcDiagContent ? elements.lcDiagContent.textContent : "");
        openFullOutputModal(`Full Output (${tc ? tc.test_name : "Sample"})`, text);
      } else {
        openLeftSubmissions();
      }
    });
  }
  if (elements.btnOpenCustomLeft) {
    elements.btnOpenCustomLeft.addEventListener("click", () => openLeftSubmissions());
  }
  if (elements.btnCopySubCe) {
    elements.btnCopySubCe.addEventListener("click", () => {
      navigator.clipboard.writeText(elements.subDetailCeText ? elements.subDetailCeText.textContent : "");
    });
  }
  if (elements.btnCopySubStderr) {
    elements.btnCopySubStderr.addEventListener("click", () => {
      navigator.clipboard.writeText(elements.subDetailStderrText ? elements.subDetailStderrText.textContent : "");
    });
  }
  if (elements.btnCopySubInput) {
    elements.btnCopySubInput.addEventListener("click", () => {
      navigator.clipboard.writeText(elements.subDetailInputText ? elements.subDetailInputText.textContent : "");
    });
  }
  if (elements.btnCopySubOutput) {
    elements.btnCopySubOutput.addEventListener("click", () => {
      navigator.clipboard.writeText(elements.subDetailOutputText ? elements.subDetailOutputText.textContent : "");
    });
  }
  if (elements.btnCopySubExpected) {
    elements.btnCopySubExpected.addEventListener("click", () => {
      navigator.clipboard.writeText(elements.subDetailExpectedText ? elements.subDetailExpectedText.textContent : "");
    });
  }
  if (elements.btnCopySubCode) {
    elements.btnCopySubCode.addEventListener("click", () => {
      navigator.clipboard.writeText(elements.subDetailCodeText ? elements.subDetailCodeText.textContent : "");
    });
  }
  if (elements.btnLoadSubCode) {
    elements.btnLoadSubCode.addEventListener("click", async () => {
      const entry = state.activeSubmissionEntry;
      if (!entry || !entry.code) return;
      if (entry.lang && entry.lang !== state.activeLang) {
        if (elements.langSelect) {
          elements.langSelect.value = entry.lang;
        }
        state.activeLang = entry.lang;
      }
      state.activeRefPath = null;
      if (elements.refSubmissionSelect) elements.refSubmissionSelect.value = "";
      await loadActiveCode(true);
      setEditorCode(entry.code, state.activeLang);
      await saveCodeToDisk();
    });
  }

  // View tabs (Test Verdicts vs Sample Cases vs Custom Input vs Stress Tester)
  elements.viewTabs.forEach((tab) => {
    tab.addEventListener("click", () => {
      setConsoleView(tab.dataset.view);
    });
  });

  // Sample Test Cases Editor Actions (Sample Suite Only)
  if (elements.btnEditActiveSample) {
    elements.btnEditActiveSample.addEventListener("click", async () => {
      if (!state.activeTestcase || state.activeTestcase.suite !== "sample") return;
      const stem = (state.activeTestcase.test_name || "").replace(/^sample\//, "");
      if (!stem) return;
      await loadSampleTestsList(stem);
      setConsoleView("samples");
      if (elements.sampleEditInput && !elements.sampleEditInput.disabled) {
        elements.sampleEditInput.focus();
      }
    });
  }
  const handleSampleInputChange = () => {
    state.sampleDirty = true;
    setSampleSaveStatus("Unsaved changes", "dirty");
  };
  const handleSampleKeydown = (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") {
      e.preventDefault();
      e.stopPropagation();
      saveActiveSampleTest();
    }
  };
  if (elements.sampleEditInput) {
    elements.sampleEditInput.addEventListener("input", handleSampleInputChange);
    elements.sampleEditInput.addEventListener("keydown", handleSampleKeydown);
  }
  if (elements.sampleEditExpected) {
    elements.sampleEditExpected.addEventListener("input", handleSampleInputChange);
    elements.sampleEditExpected.addEventListener("keydown", handleSampleKeydown);
  }
  if (elements.btnSaveSample) {
    elements.btnSaveSample.addEventListener("click", () => saveActiveSampleTest());
  }
  if (elements.btnResetSample) {
    elements.btnResetSample.addEventListener("click", () => {
      if (state.activeSampleName) resetSampleCase(state.activeSampleName);
    });
  }
  if (elements.btnResetAllSamples) {
    elements.btnResetAllSamples.addEventListener("click", () => resetAllSampleCases());
  }
  if (elements.btnRunEditedSamples) {
    elements.btnRunEditedSamples.addEventListener("click", () => startJudging("sample"));
  }

  // Diff Mode Switcher
  if (elements.btnModeText) {
    elements.btnModeText.addEventListener("click", () => setDiffViewMode("text"));
  }
  if (elements.btnModeDiff) {
    elements.btnModeDiff.addEventListener("click", () => setDiffViewMode("diff"));
  }

  // Pin Active Testcase to My Tests
  if (elements.btnPinActiveTest) {
    elements.btnPinActiveTest.addEventListener("click", async () => {
      if (!state.activeTestcase) return;
      const baseName = `pinned-${(state.activeTestcase.test_name || "test").replace(/[\/\\:]/g, "-")}`;
      const name = prompt("Enter a name for this custom testcase:", baseName);
      if (!name) return;
      await saveCustomTest(
        name,
        state.activeTestcase.input_preview || "",
        state.activeTestcase.expected_preview || ""
      );
    });
  }

  // Custom Input Actions
  if (elements.btnRunCustom) {
    elements.btnRunCustom.addEventListener("click", runCustomInput);
  }
  if (elements.btnSaveCustomTest) {
    elements.btnSaveCustomTest.addEventListener("click", async () => {
      const stdin = elements.customStdinInput ? elements.customStdinInput.value : "";
      if (!stdin.trim()) {
        alert("Please enter some input text before saving.");
        return;
      }
      const defaultName = `custom-${state.customTests.length + 1}`;
      const name = prompt("Enter a name for this custom testcase:", defaultName);
      if (!name) return;
      const expected = elements.customStdoutPre ? elements.customStdoutPre.textContent : "";
      await saveCustomTest(name, stdin, expected);
    });
  }
  if (elements.btnRunCustomTests) {
    elements.btnRunCustomTests.addEventListener("click", () => startJudging("custom"));
  }

  // Stress Testing Actions
  if (elements.btnRunStress) {
    elements.btnRunStress.addEventListener("click", runStressTest);
  }
  if (elements.btnInsertGenStarter) {
    elements.btnInsertGenStarter.addEventListener("click", () => {
      if (!elements.stressGenEditor) return;
      const lang = (elements.stressGenLang && elements.stressGenLang.value) || "python";
      elements.stressGenEditor.value = getGeneratorStarterCode(lang);
      setStressGenStatus("Inserted seeded generator starter. Edit and click Save Generator.", "success");
    });
  }
  if (elements.btnSaveGenerator) {
    elements.btnSaveGenerator.addEventListener("click", saveGeneratorConfig);
  }
  if (elements.stressGenLang) {
    elements.stressGenLang.addEventListener("change", () => {
      if (state.activeContestId && state.activeProblemId) {
        loadProblemGeneratorConfig(state.activeContestId, state.activeProblemId, elements.stressGenLang.value);
      }
      setStressGenStatus("");
    });
  }
  if (elements.btnReplayStressSeed) {
    elements.btnReplayStressSeed.addEventListener("click", async () => {
      if (_lastStressSeed === null) return;
      if (elements.stressSeedInput) elements.stressSeedInput.value = String(_lastStressSeed);
      if (elements.stressIterations) elements.stressIterations.value = "1";
      await runStressTest();
    });
  }
  if (elements.btnPinStressInput) {
    elements.btnPinStressInput.addEventListener("click", async () => {
      const stdin = elements.stressInputContent ? elements.stressInputContent.textContent : "";
      const expected = elements.stressExpectedContent ? elements.stressExpectedContent.textContent : "";
      if (!stdin.trim()) return;
      const name = prompt("Enter a name for this counterexample testcase:", `stress-fail-${Date.now() % 10000}`);
      if (!name) return;
      await saveCustomTest(name, stdin, expected);
    });
  }
  if (elements.btnCopyStressInput) {
    elements.btnCopyStressInput.addEventListener("click", () => {
      const text = elements.stressInputContent ? elements.stressInputContent.textContent : "";
      navigator.clipboard.writeText(text);
    });
  }
  if (elements.btnCopyStressActual) {
    elements.btnCopyStressActual.addEventListener("click", () => {
      const text = elements.stressActualContent ? elements.stressActualContent.textContent : "";
      navigator.clipboard.writeText(text);
    });
  }
  if (elements.btnCopyStressExpected) {
    elements.btnCopyStressExpected.addEventListener("click", () => {
      const text = elements.stressExpectedContent ? elements.stressExpectedContent.textContent : "";
      navigator.clipboard.writeText(text);
    });
  }

  // Copy IO Buttons for LeetCode Inspector
  if (elements.btnCopyLcInput) {
    elements.btnCopyLcInput.addEventListener("click", () => {
      const text = elements.lcInputContent ? elements.lcInputContent.textContent : "";
      navigator.clipboard.writeText(text);
    });
  }
  if (elements.btnCopyLcOutput) {
    elements.btnCopyLcOutput.addEventListener("click", () => {
      const text = elements.lcActualContent ? elements.lcActualContent.textContent : "";
      navigator.clipboard.writeText(text);
    });
  }
  if (elements.btnCopyLcExpected) {
    elements.btnCopyLcExpected.addEventListener("click", () => {
      const text = elements.lcExpectedContent ? elements.lcExpectedContent.textContent : "";
      navigator.clipboard.writeText(text);
    });
  }
  if (elements.btnToggleAllTests) {
    elements.btnToggleAllTests.addEventListener("click", () => {
      state.isAllTestsOpen = !state.isAllTestsOpen;
      if (elements.lcAllTestsTable) {
        elements.lcAllTestsTable.style.display = state.isAllTestsOpen ? "flex" : "none";
      }
      if (elements.lcAllTestsChevron) {
        elements.lcAllTestsChevron.style.transform = state.isAllTestsOpen ? "rotate(90deg)" : "rotate(0deg)";
      }
    });
  }

  // Toolchain modal open & close
  elements.btnToolchainStatus.addEventListener("click", () => {
    elements.toolchainModal.style.display = "flex";
    fetchToolchainStatus();
    refreshIcons();
  });

  elements.btnCloseModal.addEventListener("click", () => {
    elements.toolchainModal.style.display = "none";
  });

  elements.btnRefreshToolchains.addEventListener("click", fetchToolchainStatus);

  // Close modal when clicking backdrop
  elements.toolchainModal.addEventListener("click", (e) => {
    if (e.target === elements.toolchainModal) {
      elements.toolchainModal.style.display = "none";
    }
  });

  if (elements.btnCloseFullOutput && elements.fullOutputModal) {
    elements.btnCloseFullOutput.addEventListener("click", () => {
      elements.fullOutputModal.style.display = "none";
    });
    elements.fullOutputModal.addEventListener("click", (e) => {
      if (e.target === elements.fullOutputModal) {
        elements.fullOutputModal.style.display = "none";
      }
    });
  }
  if (elements.btnCopyFullOutput) {
    elements.btnCopyFullOutput.addEventListener("click", () => {
      const text = elements.fullOutputText ? elements.fullOutputText.textContent : "";
      navigator.clipboard.writeText(text);
    });
  }

  // Zoom In / Zoom Out Controls
  if (elements.btnZoomIn) {
    elements.btnZoomIn.addEventListener("click", zoomIn);
  }
  if (elements.btnZoomOut) {
    elements.btnZoomOut.addEventListener("click", zoomOut);
  }
  if (elements.btnZoomReset) {
    elements.btnZoomReset.addEventListener("click", zoomReset);
  }

  // Word Wrap Toggle Control
  if (elements.btnToggleWrap) {
    elements.btnToggleWrap.addEventListener("click", toggleWordWrap);
  }

  // Ctrl + Mouse Wheel Zoom inside workspace editor body
  if (elements.editorBody) {
    elements.editorBody.addEventListener("wheel", (e) => {
      if (e.ctrlKey) {
        e.preventDefault();
        if (e.deltaY < 0) {
          zoomIn();
        } else if (e.deltaY > 0) {
          zoomOut();
        }
      }
    }, { passive: false });
  }

  // Capture-phase Ctrl+K / Cmd+K so Command Palette opens even when Monaco has focus
  window.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
      e.preventDefault();
      e.stopPropagation();
      if (elements.commandPaletteModal && elements.commandPaletteModal.style.display === "flex") {
        closeCommandPalette();
      } else {
        openCommandPalette();
      }
    }
  }, true);

  // Global Keyboard Shortcuts
  document.addEventListener("keydown", (e) => {
    // Alt + Z: Toggle Word Wrap (VS Code standard)
    if (e.altKey && e.key.toLowerCase() === "z") {
      e.preventDefault();
      toggleWordWrap();
    }
    if ((e.ctrlKey || e.metaKey) && (e.key === "=" || e.key === "+")) {
      e.preventDefault();
      zoomIn();
    }
    if ((e.ctrlKey || e.metaKey) && (e.key === "-" || e.key === "_")) {
      e.preventDefault();
      zoomOut();
    }
    if ((e.ctrlKey || e.metaKey) && e.key === "0") {
      e.preventDefault();
      zoomReset();
    }
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "b") {
      e.preventDefault();
      toggleSidebar();
    }
    if ((e.ctrlKey || e.metaKey) && e.key === "\\") {
      e.preventDefault();
      toggleNavSidebar();
    }
    if ((e.ctrlKey || e.metaKey) && e.key === "s") {
      e.preventDefault();
      saveCodeToDisk();
    }
    // Ctrl + ' (or Cmd + ') to Run Samples
    if ((e.ctrlKey || e.metaKey) && (e.key === "'" || e.code === "Quote")) {
      e.preventDefault();
      startJudging("sample");
    }
    // Ctrl + Enter (or Cmd + Enter) to Judge All
    if ((e.ctrlKey || e.metaKey) && (e.key === "Enter" || e.code === "Enter")) {
      e.preventDefault();
      startJudging("all");
    }
  });

  // Auto-sync polling every 2 seconds
  setInterval(async () => {
    if (!state.autoSync || state.isDirty || state.isReferenceMode || !state.activeProblemId) {
      return;
    }
    try {
      const url = `/api/problems/${state.activeContestId}/${state.activeProblemId}/code?lang=${state.activeLang}`;
      const res = await fetch(url);
      if (res.ok) {
        const data = await res.json();
        if (data.last_modified > state.lastModified) {
          setEditorCode(data.code, data.lang);
          state.lastModified = data.last_modified;
        }
      }
    } catch (e) {
      // Ignore background sync errors
    }
  }, 2000);
}

// =====================================================================
// Responsive Mobile Pane Switcher (< 1024px)
// =====================================================================

function setMobilePane(paneName) {
  const target = paneName === "workspace" ? "workspace" : "statement";
  document.body.dataset.mobilePane = target;
  if (elements.mobilePaneSwitcher) {
    elements.mobilePaneSwitcher.querySelectorAll(".mobile-pane-tab").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.pane === target);
    });
  }
  if (target === "workspace" && state.monacoEditor) {
    setTimeout(() => state.monacoEditor.layout(), 40);
  }
}

function initMobileSwitcher() {
  setMobilePane("statement");
  if (!elements.mobilePaneSwitcher) return;
  elements.mobilePaneSwitcher.querySelectorAll(".mobile-pane-tab").forEach((btn) => {
    btn.addEventListener("click", () => setMobilePane(btn.dataset.pane));
  });
}

// =====================================================================
// Theme Gallery, Per-User Saved State, Local Auth, Landing Page & Drag-Drop Sidebar
// =====================================================================

const THEME_CATALOG = [
  {
    id: "leetcode-dark",
    name: "LeetCode Dark",
    desc: "Classic dark practice canvas & Monaco Obsidian",
    monaco: "obsidian-dark",
    isLight: false,
    swatches: ["#0F0F0F", "#1E1E1E", "#FFA116", "#2CBA5C"],
  },
  {
    id: "midnight-blue",
    name: "Midnight Navy",
    desc: "Deep slate workspace & crisp cyan highlights",
    monaco: "midnight-navy",
    isLight: false,
    swatches: ["#090E1A", "#0F172A", "#38BDF8", "#34D399"],
  },
  {
    id: "catppuccin-mocha",
    name: "Catppuccin Mocha",
    desc: "Warm pastel dark palette for long sessions",
    monaco: "catppuccin-mocha",
    isLight: false,
    swatches: ["#11111B", "#1E1E2E", "#FAB387", "#A6E3A1"],
  },
  {
    id: "github-dark",
    name: "GitHub Dark",
    desc: "High-contrast developer dark neutral palette",
    monaco: "github-dark",
    isLight: false,
    swatches: ["#010409", "#0D1117", "#58A6FF", "#3FB950"],
  },
  {
    id: "clean-light",
    name: "Clean Light",
    desc: "Bright paper-clean workspace & light statement",
    monaco: "clean-light",
    isLight: true,
    swatches: ["#F1F5F9", "#FFFFFF", "#D97706", "#16A34A"],
  },
  {
    id: "nord-frost",
    name: "Nord Frost",
    desc: "Arctic slate palette & frosty blue-green tones",
    monaco: "nord-frost",
    isLight: false,
    swatches: ["#242933", "#2E3440", "#88C0D0", "#A3BE8C"],
  },
];

function getThemeMeta(themeId) {
  return THEME_CATALOG.find((t) => t.id === themeId) || THEME_CATALOG[0];
}

function registerMonacoThemes() {
  if (!window.monaco || !window.monaco.editor) return;
  window.monaco.editor.defineTheme("obsidian-dark", {
    base: "vs-dark",
    inherit: true,
    rules: [
      { token: "comment", foreground: "6A9955", fontStyle: "italic" },
      { token: "keyword", foreground: "C586C0" },
      { token: "string", foreground: "CE9178" },
      { token: "number", foreground: "B5CEA8" },
      { token: "type", foreground: "4EC9B0" },
    ],
    colors: {
      "editor.background": "#1E1E1E",
      "editor.foreground": "#D4D4D4",
      "editorLineNumber.foreground": "#6E7681",
      "editorLineNumber.activeForeground": "#D4D4D4",
      "editorGutter.background": "#1E1E1E",
      "editor.lineHighlightBackground": "#282828",
      "editorCursor.foreground": "#F5F5F5",
      "editor.selectionBackground": "#264F78",
    },
  });
  window.monaco.editor.defineTheme("midnight-navy", {
    base: "vs-dark",
    inherit: true,
    rules: [
      { token: "comment", foreground: "64748B", fontStyle: "italic" },
      { token: "keyword", foreground: "7DD3FC" },
      { token: "string", foreground: "86EFAC" },
      { token: "number", foreground: "FDE047" },
    ],
    colors: {
      "editor.background": "#0F172A",
      "editor.foreground": "#F8FAFC",
      "editorLineNumber.foreground": "#475569",
      "editorGutter.background": "#0F172A",
      "editor.lineHighlightBackground": "#1E293B",
      "editor.selectionBackground": "#1D4ED855",
    },
  });
  window.monaco.editor.defineTheme("catppuccin-mocha", {
    base: "vs-dark",
    inherit: true,
    rules: [
      { token: "comment", foreground: "6C7086", fontStyle: "italic" },
      { token: "keyword", foreground: "CBA6F7" },
      { token: "string", foreground: "A6E3A1" },
      { token: "number", foreground: "FAB387" },
    ],
    colors: {
      "editor.background": "#1E1E2E",
      "editor.foreground": "#CDD6F4",
      "editorLineNumber.foreground": "#585B70",
      "editorGutter.background": "#1E1E2E",
      "editor.lineHighlightBackground": "#31324480",
      "editor.selectionBackground": "#45475A99",
    },
  });
  window.monaco.editor.defineTheme("github-dark", {
    base: "vs-dark",
    inherit: true,
    rules: [
      { token: "comment", foreground: "8B949E", fontStyle: "italic" },
      { token: "keyword", foreground: "FF7B72" },
      { token: "string", foreground: "A5D6FF" },
      { token: "number", foreground: "79C0FF" },
    ],
    colors: {
      "editor.background": "#0D1117",
      "editor.foreground": "#E6EDF3",
      "editorLineNumber.foreground": "#6E7681",
      "editorGutter.background": "#0D1117",
      "editor.lineHighlightBackground": "#161B22",
      "editor.selectionBackground": "#1F6FEB4D",
    },
  });
  window.monaco.editor.defineTheme("clean-light", {
    base: "vs",
    inherit: true,
    rules: [],
    colors: {
      "editor.background": "#FFFFFF",
      "editor.foreground": "#0F172A",
      "editorLineNumber.foreground": "#94A3B8",
      "editorGutter.background": "#FFFFFF",
      "editor.lineHighlightBackground": "#F1F5F9",
      "editor.selectionBackground": "#BFDBFE",
    },
  });
  window.monaco.editor.defineTheme("nord-frost", {
    base: "vs-dark",
    inherit: true,
    rules: [
      { token: "comment", foreground: "616E88", fontStyle: "italic" },
      { token: "keyword", foreground: "81A1C1" },
      { token: "string", foreground: "A3BE8C" },
      { token: "number", foreground: "B48EAD" },
    ],
    colors: {
      "editor.background": "#2E3440",
      "editor.foreground": "#ECEFF4",
      "editorLineNumber.foreground": "#616E88",
      "editorGutter.background": "#2E3440",
      "editor.lineHighlightBackground": "#3B4252",
      "editor.selectionBackground": "#434C5E",
    },
  });
}

function syncStatementIframeTheme() {
  const meta = getThemeMeta(state.theme);
  try {
    if (elements.pdfViewer && elements.pdfViewer.contentWindow) {
      elements.pdfViewer.contentWindow.postMessage(
        { type: "sync_statement_theme", isLight: Boolean(meta.isLight) },
        "*"
      );
    }
  } catch (e) {}
  try {
    const doc = elements.pdfViewer && elements.pdfViewer.contentDocument;
    if (!doc) return;
    const mountTarget = doc.body || doc.documentElement;
    if (!mountTarget) return;
    const old = doc.getElementById("lc-iframe-theme-sync");
    if (old) old.remove();

    const meta = getThemeMeta(state.theme);
    if (meta.id === "leetcode-dark") return;

    const style = doc.createElement("style");
    style.id = "lc-iframe-theme-sync";
    if (meta.isLight) {
      style.textContent = `
        :root {
          color-scheme: light !important;
          --paper: #FFFFFF !important;
          --panel: #F8FAFC !important;
          --ink: #0F172A !important;
          --muted: #475569 !important;
          --accent: #0F172A !important;
          --rule: rgba(15, 23, 42, 0.12) !important;
          --line: rgba(15, 23, 42, 0.12) !important;
          --bg-app: #FFFFFF !important;
          --bg-panel: #F8FAFC !important;
          --bg-surface-subtle: #F1F5F9 !important;
          --border-subtle: rgba(15, 23, 42, 0.12) !important;
          --text-primary: #0F172A !important;
          --text-secondary: #334155 !important;
          --text-muted: #64748B !important;
        }
        html, body { background: #FFFFFF !important; background-color: #FFFFFF !important; color: #0F172A !important; }
        h1, h1.title, .title-row h1, h2, .section-title, h3, h4, strong, b, .dp-analysis-card h3 { color: #0F172A !important; }
        header, header#title-block-header, h2, .section-title, hr, .page-break { border-color: #E2E8F0 !important; }
        p, li, td, span, div, em, .subtitle, .meta, h1 + p em, .sample h3, .example h3 { color: #1E293B !important; }
        h1 .letter, .letter { color: #16A34A !important; }
        .meta-chip, .obsidian-origin-banner, .problem-meta-bar, .meta-pill, .problem-chip, .tag-chip {
          background: #F1F5F9 !important;
          background-color: #F1F5F9 !important;
          color: #334155 !important;
          border-color: #CBD5E1 !important;
        }
        code, pre, div.sourceCode, .io-card, .insight-box, .explain, .example-explanation, .dp-analysis-card, .dp-analysis-card pre, .sample-box, .sample-test, .io-block, blockquote {
          background: #F8FAFC !important;
          background-color: #F8FAFC !important;
          color: #0F172A !important;
          border-color: #CBD5E1 !important;
        }
        .io-card pre { background: transparent !important; border: none !important; }
        .io-card .io-header, .io-card-header, th { background: #F1F5F9 !important; color: #0F172A !important; border-color: #CBD5E1 !important; }
        .io-card-title, .io-card .io-body, .io-card pre, .dp-analysis-card p, .dp-analysis-card li, pre code { color: #0F172A !important; }
        td { background: #FFFFFF !important; color: #1E293B !important; border-color: #CBD5E1 !important; }
        .obsidian-ext-link, a, a:visited, .source-link { color: #2563EB !important; }
      `;
    } else {
      style.textContent = `
        :root {
          --paper: ${meta.swatches[1]} !important;
          --bg-app: ${meta.swatches[1]} !important;
        }
        html, body { background: ${meta.swatches[1]} !important; background-color: ${meta.swatches[1]} !important; }
      `;
    }
    mountTarget.appendChild(style);
  } catch (e) {}
}

function applyTheme(themeId, { skipSave = false } = {}) {
  const meta = getThemeMeta(themeId);
  state.theme = meta.id;
  if (meta.id === "leetcode-dark") {
    document.documentElement.removeAttribute("data-theme");
  } else {
    document.documentElement.setAttribute("data-theme", meta.id);
  }
  try {
    localStorage.setItem("localcp_active_theme", meta.id);
  } catch (e) {}

  if (window.monaco && window.monaco.editor) {
    window.monaco.editor.setTheme(meta.monaco);
  }
  syncStatementIframeTheme();

  if (elements.themeGalleryGrid && elements.themeGalleryGrid.children.length > 0) {
    renderThemeGalleryModal();
  }
  if (!skipSave) {
    scheduleUserStateSave(250);
  }
}

function renderThemeGalleryModal() {
  if (!elements.themeGalleryGrid) return;
  elements.themeGalleryGrid.innerHTML = "";
  THEME_CATALOG.forEach((t) => {
    const card = document.createElement("button");
    card.type = "button";
    card.className = `theme-swatch-card${state.theme === t.id ? " active" : ""}`;
    card.innerHTML = `
      <div class="theme-swatch-preview" style="background:${t.swatches[0]};">
        <div class="theme-swatch-dots">
          <span style="background:${t.swatches[2]}"></span>
          <span style="background:${t.swatches[3]}"></span>
          <span style="background:${t.swatches[1]}; border:1px solid rgba(128,128,128,0.4);"></span>
        </div>
        <div class="theme-swatch-bars">
          <span style="flex:1; background:${t.swatches[1]};"></span>
          <span style="flex:2; background:${t.swatches[1]};"></span>
        </div>
      </div>
      <div class="theme-swatch-meta">
        <strong>${escapeHtml(t.name)}</strong>
        <span>${escapeHtml(t.desc)}</span>
      </div>
    `;
    card.addEventListener("click", () => applyTheme(t.id));
    elements.themeGalleryGrid.appendChild(card);
  });
}

function openThemeModal() {
  if (!elements.themeModal) return;
  renderThemeGalleryModal();
  elements.themeModal.style.display = "flex";
  refreshIcons();
}

let _userStateSaveTimer = null;
let _userStatePendingSync = false;

function collectUserStatePayload() {
  return {
    theme: state.theme,
    layout: {
      navSidebarOpen: Boolean(state.layout.navSidebarOpen),
      sidebarDock: state.layout.sidebarDock === "right" ? "right" : "left",
      sidebarWidth: Number(state.layout.sidebarWidth || 245),
      statementWidth: state.layout.statementWidth || null,
      swapPanes: Boolean(state.layout.swapPanes),
    },
    timers: {
      mode: state.timer.mode,
      contests: state.timer.contests,
    },
    problem_statuses: state.allProblemStatuses || {},
    preferences: {
      activeContestId: state.activeContestId,
      activeProblemId: state.activeProblemId,
      activeLang: state.activeLang,
      compare_modes: state.compareModeByProblem || {},
    },
    reviews: state.reviews || {},
    cf_handle: state.cfHandle || "",
    updated_at: Date.now(),
  };
}

let _checkerOpenerEl = null;

function getActiveCompareMode() {
  if (!state.activeContestId || !state.activeProblemId) return "auto";
  const key = getReviewKey(state.activeContestId, state.activeProblemId);
  return (state.compareModeByProblem && state.compareModeByProblem[key]) || "auto";
}

function syncCompareModeControl() {
  const mode = getActiveCompareMode();
  const chkEnabled = Boolean(state.activeCheckerConfig && state.activeCheckerConfig.enabled);
  const chkMode = (state.activeCheckerConfig && state.activeCheckerConfig.mode) || "checker";
  if (elements.compareModeSelect) {
    elements.compareModeSelect.value = mode;
    const autoOpt = elements.compareModeSelect.querySelector('option[value="auto"]');
    if (autoOpt) {
      if (chkEnabled && chkMode === "interactive") {
        autoOpt.textContent = "Compare: Auto (Interactive)";
      } else if (chkEnabled) {
        autoOpt.textContent = "Compare: Auto (Checker)";
      } else if (state.activeProblem && state.activeProblem.validation_mode === "interactive") {
        autoOpt.textContent = "Compare: Auto (Interactive?)";
      } else if (state.activeProblem && state.activeProblem.validation_mode === "float") {
        autoOpt.textContent = "Compare: Auto (Float)";
      } else {
        autoOpt.textContent = "Compare: Auto";
      }
    }
  }
  const hasBundled = Boolean(state.activeProblem && state.activeProblem.has_bundled_validator);
  if (elements.btnOpenChecker) {
    elements.btnOpenChecker.classList.toggle("is-configured", chkEnabled);
    elements.btnOpenChecker.title = chkEnabled
      ? (chkMode === "interactive" ? "Interactive interactor enabled for this problem" : "Custom checker enabled for this problem")
      : hasBundled
        ? "Problem archive includes output_validators preview (click to inspect)"
        : "Configure custom special judge / interactive interactor";
  }
  if (elements.checkerActiveDot) {
    elements.checkerActiveDot.style.display = chkEnabled ? "inline-block" : "none";
  }
}

function syncCheckerModalModeUI(mode) {
  const isInt = mode === "interactive";
  if (elements.checkerModalTitle) {
    elements.checkerModalTitle.textContent = isInt
      ? "Interactive Problem Interactor"
      : "Custom Special Judge / Output Checker";
  }
  if (elements.checkerConventionSelect) {
    const stdOpt = elements.checkerConventionSelect.querySelector('option[value="standard"]');
    const domOpt = elements.checkerConventionSelect.querySelector('option[value="domjudge"]');
    if (stdOpt) {
      stdOpt.textContent = isInt
        ? "Standard (argv: in ans, bidirectional stdio, exit 0=AC)"
        : "Standard (argv: in ans out, exit 0=AC)";
    }
    if (domOpt) {
      domOpt.textContent = isInt
        ? "DOMjudge (argv: in ans feedback_dir, bidirectional stdio, exit 42=AC / 43=WA)"
        : "DOMjudge (argv: in ans feedback_dir, stdin=out, exit 42=AC / 43=WA)";
    }
  }
  if (elements.checkerEnabledLabel) {
    elements.checkerEnabledLabel.innerHTML = isInt
      ? "Enable this interactor automatically in <strong>Compare: Auto</strong> mode"
      : "Enable this custom checker automatically in <strong>Compare: Auto</strong> mode";
  }
  if (elements.checkerEditorLabel) {
    elements.checkerEditorLabel.textContent = isInt ? "Interactor Source Code" : "Checker Source Code";
  }
  if (elements.checkerCodeEditor) {
    elements.checkerCodeEditor.placeholder = isInt
      ? "# Write your interactive judge here (remember flush=True!), or click 'Insert Starter'..."
      : "# Write your custom output validator here, or click 'Insert Starter'...";
  }
  if (elements.checkerFooterNote) {
    elements.checkerFooterNote.textContent = isInt
      ? "Runs sequentially with deadlock/idleness detection and turn-by-turn transcript capture"
      : "Runs isolated per test case (5s / 512 MB cap) inside your user workspace";
  }
  if (elements.btnSaveChecker) {
    elements.btnSaveChecker.textContent = isInt ? "Save Interactor" : "Save Checker";
  }
}

function getInteractorStarterCode(lang, convention) {
  const isDom = convention === "domjudge";
  const acCode = isDom ? 42 : 0;
  const waCode = isDom ? 43 : 1;
  if (lang === "cpp") {
    return [
      "#include <bits/stdc++.h>",
      "using namespace std;",
      "",
      `// ${isDom ? "DOMjudge" : "Standard"} Interactive Judge: argv[1]=in, argv[2]=ans${isDom ? ", argv[3]=feedback_dir" : ""}`,
      `// Remember to flush stdout after every write! Exit ${acCode}=AC, ${waCode}=WA.`,
      "int main(int argc, char** argv) {",
      "    ifstream fin(argv[1]);",
      "    int secret = 42;",
      "    if (!(fin >> secret)) secret = 42;",
      "    int n = 100;",
      "    cout << n << '\\n' << flush;",
      "    string op;",
      "    int x;",
      "    for (int q = 0; q < 20 && cin >> op >> x; ++q) {",
      "        if (op == \"!\") {",
      "            if (x == secret) return " + acCode + ";",
      "            cerr << \"Wrong guess: expected \" << secret << \", got \" << x << '\\n';",
      "            return " + waCode + ";",
      "        }",
      "        if (x < secret) cout << '<' << '\\n' << flush;",
      "        else if (x > secret) cout << '>' << '\\n' << flush;",
      "        else cout << '=' << '\\n' << flush;",
      "    }",
      "    cerr << \"No final answer within query limit\\n\";",
      "    return " + waCode + ";",
      "}",
    ].join("\n");
  }
  if (lang === "java") {
    return [
      "import java.io.*;",
      "import java.util.*;",
      "",
      "public class Interactor {",
      "    public static void main(String[] args) throws Exception {",
      "        int secret = 42;",
      "        try (Scanner fin = new Scanner(new FileInputStream(args[0]))) {",
      "            if (fin.hasNextInt()) secret = fin.nextInt();",
      "        }",
      "        PrintWriter out = new PrintWriter(System.out, true);",
      "        Scanner in = new Scanner(System.in);",
      "        out.println(100);",
      "        for (int q = 0; q < 20 && in.hasNext(); q++) {",
      "            String op = in.next();",
      "            int x = in.nextInt();",
      "            if (\"!\".equals(op)) {",
      `                if (x == secret) System.exit(${acCode});`,
      "                System.err.println(\"Wrong guess: expected \" + secret + \", got \" + x);",
      `                System.exit(${waCode});`,
      "            }",
      "            if (x < secret) out.println(\"<\");",
      "            else if (x > secret) out.println(\">\");",
      "            else out.println(\"=\");",
      "        }",
      "        System.err.println(\"No final answer within query limit\");",
      `        System.exit(${waCode});`,
      "    }",
      "}",
    ].join("\n");
  }
  return [
    "import sys",
    "from pathlib import Path",
    "",
    `# ${isDom ? "DOMjudge" : "Standard"} Interactive Judge: argv=[script, in_path, ans_path${isDom ? ", feedback_dir" : ""}]`,
    `# Always pass flush=True when writing to stdout! Exit ${acCode}=AC, ${waCode}=WA.`,
    "in_text = Path(sys.argv[1]).read_text(encoding='utf-8', errors='replace').split()",
    "secret = int(in_text[0]) if in_text else 42",
    "print(100, flush=True)",
    "for _ in range(20):",
    "    line = sys.stdin.readline()",
    "    if not line:",
    "        break",
    "    parts = line.split()",
    "    if len(parts) < 2:",
    "        sys.stderr.write(f'Invalid query: {line!r}\\n')",
    `        sys.exit(${waCode})`,
    "    op, x = parts[0], int(parts[1])",
    "    if op == '!':",
    "        if x == secret:",
    `            sys.exit(${acCode})`,
    "        sys.stderr.write(f'Wrong guess: expected {secret}, got {x}\\n')",
    `        sys.exit(${waCode})`,
    "    print('<' if x < secret else ('>' if x > secret else '='), flush=True)",
    "sys.stderr.write('No final answer within query limit\\n')",
    `sys.exit(${waCode})`,
  ].join("\n");
}

async function loadProblemCheckerConfig(contestId, problemId) {
  if (!contestId || !problemId) return;
  try {
    const res = await fetch(`/api/problems/${encodeURIComponent(contestId)}/${encodeURIComponent(problemId)}/checker`);
    if (!res.ok) return;
    const data = await res.json();
    if (state.activeContestId !== contestId || state.activeProblemId !== problemId) return;
    state.activeCheckerConfig = data;
    syncCompareModeControl();
  } catch (e) {}
}

function setCheckerModalStatus(msg, kind = "") {
  if (!elements.checkerModalStatus) return;
  if (!msg) {
    elements.checkerModalStatus.textContent = "";
    elements.checkerModalStatus.className = "checker-modal-status";
    return;
  }
  elements.checkerModalStatus.textContent = msg;
  elements.checkerModalStatus.className = `checker-modal-status${kind ? " is-" + kind : ""}`;
}

function getCheckerStarterCode(lang, convention) {
  const isDom = convention === "domjudge";
  if (lang === "cpp") {
    if (isDom) {
      return [
        "#include <bits/stdc++.h>",
        "using namespace std;",
        "// DOMjudge protocol: argv = [in_path, ans_path, feedback_dir], actual output on stdin",
        "// Exit 42 = AC, Exit 43 = WA",
        "int main(int argc, char* argv[]) {",
        "    ifstream fin(argv[1]), fans(argv[2]);",
        "    string a, b;",
        "    while (fans >> a) {",
        "        if (!(cin >> b) || a != b) {",
        "            cerr << \"Mismatch: expected \" << a << \", got \" << b << '\\n';",
        "            return 43;",
        "        }",
        "    }",
        "    if (cin >> b) return 43;",
        "    return 42;",
        "}",
      ].join("\n");
    }
    return [
      "#include <bits/stdc++.h>",
      "using namespace std;",
      "// Standard protocol: argv = [in_path, ans_path, actual_out_path], exit 0 = AC",
      "int main(int argc, char* argv[]) {",
      "    ifstream fin(argv[1]), fans(argv[2]), fout(argv[3]);",
      "    string a, b;",
      "    while (fans >> a) {",
      "        if (!(fout >> b) || a != b) {",
      "            cerr << \"Mismatch: expected \" << a << \", got \" << b << '\\n';",
      "            return 1;",
      "        }",
      "    }",
      "    if (fout >> b) return 1;",
      "    return 0;",
      "}",
    ].join("\n");
  }
  if (lang === "java") {
    const acCode = isDom ? "42" : "0";
    const waCode = isDom ? "43" : "1";
    const outStream = isDom ? "System.in" : "new FileInputStream(args[2])";
    return [
      "import java.io.*;",
      "import java.util.*;",
      "",
      "public class Checker {",
      "    public static void main(String[] args) throws Exception {",
      "        try (Scanner fans = new Scanner(new FileInputStream(args[1]));",
      `             Scanner fout = new Scanner(${outStream})) {`,
      "            while (fans.hasNext()) {",
      "                if (!fout.hasNext()) System.exit(" + waCode + ");",
      "                String expected = fans.next();",
      "                String actual = fout.next();",
      "                if (!expected.equals(actual)) {",
      "                    System.err.println(\"Expected \" + expected + \", got \" + actual);",
      `                    System.exit(${waCode});`,
      "                }",
      "            }",
      "            if (fout.hasNext()) System.exit(" + waCode + ");",
      "        }",
      `        System.exit(${acCode});`,
      "    }",
      "}",
    ].join("\n");
  }
  if (isDom) {
    return [
      "import sys",
      "from pathlib import Path",
      "",
      "# DOMjudge protocol: sys.argv = [script, in_path, ans_path, feedback_dir]",
      "# Actual program output is read from sys.stdin. Exit 42 = AC, 43 = WA.",
      "in_path = Path(sys.argv[1])",
      "ans_path = Path(sys.argv[2])",
      "expected = ans_path.read_text(encoding='utf-8', errors='replace').split()",
      "actual = sys.stdin.read().split()",
      "if expected == actual:",
      "    sys.exit(42)",
      "sys.stderr.write(f'Token mismatch: expected {len(expected)}, got {len(actual)}\\n')",
      "sys.exit(43)",
    ].join("\n");
  }
  return [
    "import sys",
    "from pathlib import Path",
    "",
    "# Standard protocol: sys.argv = [script, in_path, ans_path, actual_out_path]",
    "# Exit 0 = AC, non-zero = WA.",
    "in_path = Path(sys.argv[1])",
    "ans_path = Path(sys.argv[2])",
    "out_path = Path(sys.argv[3])",
    "expected = ans_path.read_text(encoding='utf-8', errors='replace').split()",
    "actual = out_path.read_text(encoding='utf-8', errors='replace').split()",
    "if expected == actual:",
    "    sys.exit(0)",
    "sys.stderr.write('Output mismatch\\n')",
    "sys.exit(1)",
  ].join("\n");
}

async function openCheckerModal() {
  if (!elements.checkerModal || !state.activeContestId || !state.activeProblemId) return;
  _checkerOpenerEl = document.activeElement;
  setCheckerModalStatus("");
  elements.checkerModal.style.display = "flex";
  refreshIcons();

  try {
    const res = await fetch(
      `/api/problems/${encodeURIComponent(state.activeContestId)}/${encodeURIComponent(state.activeProblemId)}/checker`
    );
    if (res.ok) {
      const data = await res.json();
      state.activeCheckerConfig = data;
      const effMode = data.mode || "checker";
      if (elements.checkerModeSelect) elements.checkerModeSelect.value = effMode;
      syncCheckerModalModeUI(effMode);
      if (elements.checkerLangSelect) elements.checkerLangSelect.value = data.lang || "python";
      if (elements.checkerConventionSelect) elements.checkerConventionSelect.value = data.convention || "standard";
      if (elements.checkerEnabledToggle) elements.checkerEnabledToggle.checked = Boolean(data.enabled);
      if (elements.checkerCodeEditor) elements.checkerCodeEditor.value = data.code || "";

      const bundled = Array.isArray(data.bundled_files) ? data.bundled_files : [];
      if (elements.checkerBundledBar && elements.checkerBundledSelect) {
        elements.checkerBundledSelect.innerHTML = "";
        if (bundled.length > 0) {
          bundled.forEach((f, idx) => {
            const opt = document.createElement("option");
            opt.value = String(idx);
            opt.textContent = f.filename;
            elements.checkerBundledSelect.appendChild(opt);
          });
          elements.checkerBundledBar.style.display = "flex";
        } else {
          elements.checkerBundledBar.style.display = "none";
        }
      }
      syncCompareModeControl();
    }
  } catch (err) {
    setCheckerModalStatus("Failed to load checker config.", "error");
  }

  if (elements.checkerLangSelect) elements.checkerLangSelect.focus();
}

function closeCheckerModal() {
  if (!elements.checkerModal) return;
  elements.checkerModal.style.display = "none";
  if (_checkerOpenerEl && typeof _checkerOpenerEl.focus === "function") {
    try {
      _checkerOpenerEl.focus();
    } catch (e) {}
  }
  _checkerOpenerEl = null;
}

async function saveCheckerFromModal() {
  if (!state.activeContestId || !state.activeProblemId) return;
  const mode = (elements.checkerModeSelect && elements.checkerModeSelect.value) || "checker";
  const lang = (elements.checkerLangSelect && elements.checkerLangSelect.value) || "python";
  const convention = (elements.checkerConventionSelect && elements.checkerConventionSelect.value) || "standard";
  const enabled = Boolean(elements.checkerEnabledToggle && elements.checkerEnabledToggle.checked);
  const code = (elements.checkerCodeEditor && elements.checkerCodeEditor.value) || "";
  const isInt = mode === "interactive";

  if (elements.btnSaveChecker) elements.btnSaveChecker.disabled = true;
  setCheckerModalStatus(isInt ? "Saving interactor..." : "Saving custom checker...");
  try {
    const res = await fetch(
      `/api/problems/${encodeURIComponent(state.activeContestId)}/${encodeURIComponent(state.activeProblemId)}/checker`,
      {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ mode, lang, convention, enabled, code }),
      }
    );
    const data = await res.json();
    if (!res.ok) {
      setCheckerModalStatus(data.detail || `Failed to save ${isInt ? "interactor" : "checker"} (HTTP ${res.status}).`, "error");
      return;
    }
    state.activeCheckerConfig = data;
    syncCompareModeControl();
    setCheckerModalStatus(
      enabled
        ? (isInt ? "Saved and enabled for Auto / Interactive runs." : "Saved and enabled for Auto / Custom Checker runs.")
        : (isInt ? "Interactor script saved (currently disabled)." : "Checker script saved (currently disabled)."),
      "success"
    );
  } catch (err) {
    setCheckerModalStatus("Network error while saving custom checker.", "error");
  } finally {
    if (elements.btnSaveChecker) elements.btnSaveChecker.disabled = false;
  }
}

function scheduleUserStateSave(delayMs = 400) {
  _userStatePendingSync = true;
  if (_userStateSaveTimer) clearTimeout(_userStateSaveTimer);
  _userStateSaveTimer = setTimeout(() => {
    saveUserStateToServer();
  }, Math.max(50, delayMs));
}

async function saveUserStateToServer({ keepalive = false } = {}) {
  if (_userStateSaveTimer) {
    clearTimeout(_userStateSaveTimer);
    _userStateSaveTimer = null;
  }
  _userStatePendingSync = false;
  try {
    await fetch("/api/user/state", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(collectUserStatePayload()),
      keepalive,
    });
  } catch (e) {}
}

function applySavedUserState(userState) {
  if (!userState || typeof userState !== "object") return;
  if (userState.theme) {
    applyTheme(userState.theme, { skipSave: true });
  }
  if (userState.layout && typeof userState.layout === "object") {
    state.layout = {
      navSidebarOpen: userState.layout.navSidebarOpen !== false,
      sidebarDock: userState.layout.sidebarDock === "right" ? "right" : "left",
      sidebarWidth: Number(userState.layout.sidebarWidth || 245),
      statementWidth: userState.layout.statementWidth || null,
      swapPanes: Boolean(userState.layout.swapPanes),
    };
    applyLayoutState({ skipSave: true });
  }
  if (userState.timers && typeof userState.timers === "object") {
    state.timer.mode = userState.timers.mode === "contest" ? "contest" : "practice";
    state.timer.contests = userState.timers.contests && typeof userState.timers.contests === "object"
      ? userState.timers.contests
      : {};
    setContestMode(state.timer.mode, { skipSave: true });
    updateTimerDisplay();
  }
  if (userState.problem_statuses && typeof userState.problem_statuses === "object") {
    state.allProblemStatuses = userState.problem_statuses;
  }
  if (userState.reviews && typeof userState.reviews === "object") {
    state.reviews = userState.reviews;
    updateReviewDueBadge();
  }
  if (userState.cf_handle) {
    state.cfHandle = userState.cf_handle;
    if (elements.cfHandleInput) elements.cfHandleInput.value = userState.cf_handle;
  }
  if (userState.preferences && typeof userState.preferences === "object") {
    const prefs = userState.preferences;
    if (prefs.activeContestId) state.activeContestId = prefs.activeContestId;
    if (prefs.activeProblemId) state._pendingInitialProblemId = prefs.activeProblemId;
    if (prefs.activeLang) state.activeLang = normalizeSupportedLang(prefs.activeLang);
    if (prefs.compare_modes && typeof prefs.compare_modes === "object") {
      state.compareModeByProblem = prefs.compare_modes;
      syncCompareModeControl();
    }
  }
}

let _authMode = "login";

function hasGuestProgressOnClient() {
  try {
    const clRaw = localStorage.getItem(`localcp_checklist_${SESSION_ID}`);
    if (clRaw) {
      const parsed = JSON.parse(clRaw);
      if (parsed && parsed.contests && Object.keys(parsed.contests).length > 0) return true;
    }
    const tRaw = localStorage.getItem(`localcp_timers_${SESSION_ID}`);
    if (tRaw) {
      const parsed = JSON.parse(tRaw);
      if (parsed && parsed.contests && Object.keys(parsed.contests).length > 0) return true;
    }
  } catch (e) {}
  return false;
}

function updateLandingHeroStats() {
  const regular = (state.contests || []).filter((c) => !c.is_practice);
  const probs = regular.reduce((acc, c) => acc + ((c.problems && c.problems.length) || 0), 0);
  if (elements.landingStatContests && regular.length > 0) {
    elements.landingStatContests.textContent = String(regular.length);
  }
  if (elements.landingStatProblems && probs > 0) {
    elements.landingStatProblems.textContent = String(probs);
  }
}

function switchAuthTab(mode) {
  _authMode = mode === "signup" ? "signup" : "login";
  if (elements.btnAuthTabLogin) elements.btnAuthTabLogin.classList.toggle("active", _authMode === "login");
  if (elements.btnAuthTabSignup) elements.btnAuthTabSignup.classList.toggle("active", _authMode === "signup");
  if (elements.authDisplayWrap) elements.authDisplayWrap.style.display = _authMode === "signup" ? "flex" : "none";
  if (elements.authSubmitLabel) {
    elements.authSubmitLabel.textContent = _authMode === "signup" ? "Create Account & Open Workspace" : "Sign In & Open Workspace";
  }
  if (elements.authMigrateWrap) {
    elements.authMigrateWrap.style.display = (_authMode === "signup" && hasGuestProgressOnClient()) ? "flex" : "none";
  }
  if (elements.authErrorBox) {
    elements.authErrorBox.style.display = "none";
    elements.authErrorBox.textContent = "";
  }
}

function showLandingView(mode = "login") {
  switchAuthTab(mode);
  if (elements.btnContinueGuest) {
    const lbl = elements.btnContinueGuest.querySelector("span");
    if (lbl) {
      lbl.textContent = state.authUser
        ? `Return to Workspace (@${state.authUser.username})`
        : "Continue as Guest";
    }
  }
  document.documentElement.setAttribute("data-landing", "1");
  if (elements.landingView) elements.landingView.style.display = "flex";
  refreshIcons();
}

function hideLandingView() {
  document.documentElement.removeAttribute("data-landing");
  if (elements.landingView) elements.landingView.style.display = "none";
  if (state.monacoEditor) {
    setTimeout(() => state.monacoEditor.layout(), 40);
  }
}

function updateUserAccountUI() {
  if (!elements.userAccountLabel || !elements.userAvatarInitial) return;
  if (state.authUser) {
    const label = state.authUser.display_name || state.authUser.username;
    elements.userAccountLabel.textContent = `@${state.authUser.username}`;
    elements.userAvatarInitial.textContent = (label[0] || "U").toUpperCase();
  } else {
    elements.userAccountLabel.textContent = "Guest";
    elements.userAvatarInitial.textContent = "G";
  }
}

function renderAccountModal() {
  if (!elements.accountProfileCard) return;
  if (state.authUser) {
    const u = state.authUser;
    if (elements.accountModalTitle) elements.accountModalTitle.textContent = `@${u.username} — Saved Workspace`;
    if (elements.btnAccountLogout) elements.btnAccountLogout.style.display = "inline-flex";
    elements.accountProfileCard.innerHTML = `
      <div class="account-summary-row">
        <div class="account-avatar-lg">${escapeHtml((u.display_name || u.username)[0].toUpperCase())}</div>
        <div>
          <strong style="display:block;font-size:15px;">${escapeHtml(u.display_name || u.username)}</strong>
          <span style="font-size:12.5px;color:var(--text-secondary);">@${escapeHtml(u.username)} &bull; Local Account &bull; Isolated Workspace</span>
        </div>
      </div>
      <div class="account-stats-pair">
        <div class="timer-stat-card">
          <span class="timer-stat-label">Saved AC Problems</span>
          <strong class="timer-stat-val">${Number(u.accepted_problems || 0)}</strong>
        </div>
        <div class="timer-stat-card">
          <span class="timer-stat-label">Submissions Logged</span>
          <strong class="timer-stat-val">${Number(u.submissions_count || 0)}</strong>
        </div>
      </div>
    `;
  } else {
    if (elements.accountModalTitle) elements.accountModalTitle.textContent = "Guest Mode";
    if (elements.btnAccountLogout) elements.btnAccountLogout.style.display = "none";
    elements.accountProfileCard.innerHTML = `
      <div class="account-summary-row">
        <div class="account-avatar-lg">G</div>
        <div>
          <strong style="display:block;font-size:15px;">Guest Workspace</strong>
          <span style="font-size:12.5px;color:var(--text-secondary);">Create a free local account to tie themes, layout, accepted code &amp; standings to your username.</span>
        </div>
      </div>
    `;
  }
}

function openAccountModal() {
  if (!elements.accountModal) return;
  renderAccountModal();
  elements.accountModal.style.display = "flex";
  refreshIcons();
}

async function hydrateForActiveScope(userState = null) {
  loadSubmissionHistoryMap();
  loadChecklistLocal();
  loadAllProblemStatusesFromLocal();
  loadTimersMap();
  applySavedUserState(userState);
  await syncChecklistWithServer();
  updateUserAccountUI();
}

async function fetchAuthStatus() {
  try {
    const res = await fetch("/api/auth/me");
    if (!res.ok) return;
    const data = await res.json();
    if (data.authenticated && data.user) {
      state.authUser = data.user;
      try {
        localStorage.setItem("localcp_auth_hint", "1");
      } catch (e) {}
      hideLandingView();
      await hydrateForActiveScope(data.user_state);
    } else {
      state.authUser = null;
      if (data.effective_scope_id && data.effective_scope_id !== SESSION_ID) {
        setVerifiedGuestSessionId(data.effective_scope_id);
      }
      try {
        localStorage.removeItem("localcp_auth_hint");
      } catch (e) {}
      const enteredGuest = localStorage.getItem("localcp_guest_entered") === "1";
      await hydrateForActiveScope(data.user_state);
      if (enteredGuest) {
        hideLandingView();
      } else {
        showLandingView("login");
      }
    }
  } catch (err) {
    console.warn("Auth check fallback:", err);
  }
}

async function handleAuthFormSubmit(e) {
  e.preventDefault();
  if (!elements.authUsername || !elements.authPassword) return;
  const username = elements.authUsername.value.trim();
  const password = elements.authPassword.value;
  const displayName = elements.authDisplayName ? elements.authDisplayName.value.trim() : "";

  if (elements.btnAuthSubmit) elements.btnAuthSubmit.disabled = true;
  if (elements.authErrorBox) elements.authErrorBox.style.display = "none";

  try {
    const isSignup = _authMode === "signup";
    if (isSignup && password.length < 8) {
      throw new Error("Password must be at least 8 characters long.");
    }
    const endpoint = isSignup ? "/api/auth/signup" : "/api/auth/login";
    const body = isSignup
      ? {
          username,
          password,
          display_name: displayName,
          migrate_guest_session_id: (elements.chkMigrateGuest && elements.chkMigrateGuest.checked) ? SESSION_ID : null,
          initial_state: (elements.chkMigrateGuest && elements.chkMigrateGuest.checked) ? collectUserStatePayload() : null,
        }
      : { username, password };

    const res = await fetch(endpoint, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Authentication failed.");

    state.authUser = data.user;
    try {
      localStorage.setItem("localcp_auth_hint", "1");
    } catch (e2) {}
    elements.authPassword.value = "";
    hideLandingView();
    await hydrateForActiveScope(data.user_state);
    await loadContestsList(state.activeContestId);
    refreshIcons();
  } catch (err) {
    if (elements.authErrorBox) {
      elements.authErrorBox.textContent = err.message || "Authentication failed.";
      elements.authErrorBox.style.display = "block";
    }
  } finally {
    if (elements.btnAuthSubmit) elements.btnAuthSubmit.disabled = false;
  }
}

function enterGuestMode() {
  if (!state.authUser) {
    try {
      localStorage.setItem("localcp_guest_entered", "1");
    } catch (e) {}
  }
  hideLandingView();
  updateUserAccountUI();
}

async function logoutUser() {
  try {
    await saveUserStateToServer();
    await fetch("/api/auth/logout", { method: "POST" });
  } catch (e) {}
  state.authUser = null;
  try {
    localStorage.removeItem("localcp_auth_hint");
    localStorage.removeItem("localcp_guest_entered");
  } catch (e) {}
  if (elements.accountModal) elements.accountModal.style.display = "none";
  await hydrateForActiveScope(null);
  await loadContestsList();
  showLandingView("login");
}

function initAuthAndLandingHandlers() {
  if (elements.btnAuthTabLogin) elements.btnAuthTabLogin.addEventListener("click", () => switchAuthTab("login"));
  if (elements.btnAuthTabSignup) elements.btnAuthTabSignup.addEventListener("click", () => switchAuthTab("signup"));
  if (elements.authForm) elements.authForm.addEventListener("submit", handleAuthFormSubmit);
  if (elements.btnContinueGuest) elements.btnContinueGuest.addEventListener("click", enterGuestMode);
  if (elements.btnBrandLanding) elements.btnBrandLanding.addEventListener("click", () => showLandingView(state.authUser ? "login" : "login"));
  if (elements.btnUserAccount) elements.btnUserAccount.addEventListener("click", openAccountModal);
  if (elements.btnCloseAccountModal && elements.accountModal) {
    elements.btnCloseAccountModal.addEventListener("click", () => { elements.accountModal.style.display = "none"; });
    elements.accountModal.addEventListener("click", (e) => {
      if (e.target === elements.accountModal) elements.accountModal.style.display = "none";
    });
  }
  if (elements.btnAccountSwitchLanding) {
    elements.btnAccountSwitchLanding.addEventListener("click", () => {
      if (elements.accountModal) elements.accountModal.style.display = "none";
      showLandingView("login");
    });
  }
  if (elements.btnAccountLogout) {
    elements.btnAccountLogout.addEventListener("click", logoutUser);
  }
  if (elements.btnThemePicker) {
    elements.btnThemePicker.addEventListener("click", openThemeModal);
  }
  if (elements.btnCloseThemeModal && elements.themeModal) {
    elements.btnCloseThemeModal.addEventListener("click", () => { elements.themeModal.style.display = "none"; });
    elements.themeModal.addEventListener("click", (e) => {
      if (e.target === elements.themeModal) elements.themeModal.style.display = "none";
    });
  }
  if (elements.btnCloseThemeDone && elements.themeModal) {
    elements.btnCloseThemeDone.addEventListener("click", () => { elements.themeModal.style.display = "none"; });
  }
}

function toggleNavSidebar(forceOpen = null) {
  const open = forceOpen !== null ? Boolean(forceOpen) : !state.layout.navSidebarOpen;
  state.layout.navSidebarOpen = open;
  applyLayoutState();
}

function applyLayoutState({ skipSave = false } = {}) {
  const { navSidebarOpen, sidebarDock, sidebarWidth, statementWidth, swapPanes } = state.layout;
  if (elements.workspaceLayout) {
    elements.workspaceLayout.dataset.sidebarDock = sidebarDock === "right" ? "right" : "left";
    elements.workspaceLayout.dataset.swapPanes = swapPanes ? "true" : "false";
  }
  if (elements.paneSidebar) {
    elements.paneSidebar.classList.toggle("collapsed", !navSidebarOpen);
    if (navSidebarOpen && sidebarWidth) {
      elements.paneSidebar.style.flex = `0 0 ${sidebarWidth}px`;
    }
  }
  if (elements.resizerSidebar) {
    elements.resizerSidebar.classList.toggle("hidden", !navSidebarOpen);
  }
  if (elements.btnToggleNavSidebar) {
    elements.btnToggleNavSidebar.classList.toggle("active", Boolean(navSidebarOpen));
  }
  document.body.classList.toggle("nav-sidebar-collapsed", !navSidebarOpen);
  if (elements.panePdf && statementWidth && state.isSidebarOpen) {
    elements.panePdf.style.flex = `0 0 ${statementWidth}px`;
  }
  if (state.monacoEditor) {
    setTimeout(() => state.monacoEditor.layout(), 50);
  }
  if (!skipSave) {
    scheduleUserStateSave(300);
  }
}

function renderNavSidebar() {
  if (!elements.sidebarProblemList || !state.contestMeta || !Array.isArray(state.contestMeta.problems)) return;
  const q = (elements.sidebarFilterInput ? elements.sidebarFilterInput.value : "").trim().toLowerCase();
  elements.sidebarProblemList.innerHTML = "";

  state.contestMeta.problems.forEach((p) => {
    const label = `${p.short_name} ${p.name}`.toLowerCase();
    if (q && !label.includes(q)) return;

    const isActive = p.problem_id === state.activeProblemId;
    const isChecked = isProblemCheckedInChecklist(state.activeContestId, p.problem_id);
    const stat = state.problemStatuses[p.problem_id];
    const pTimer = state.activeContestId ? ensureProblemTimer(state.activeContestId, p.problem_id) : null;

    let badgeText = "";
    let badgeClass = "";
    if (isChecked || (stat && stat.verdict === "AC")) {
      badgeText = "AC";
      badgeClass = " is-ac";
    } else if (stat && stat.verdict) {
      badgeText = stat.verdict;
      badgeClass = " is-wa";
    }

    const timeStr = pTimer && pTimer.elapsedSec > 0 ? formatDuration(pTimer.elapsedSec, false) : "";
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `sidebar-problem-item${isActive ? " active" : ""}`;
    btn.innerHTML = `
      <div class="sidebar-prob-left">
        <span class="sidebar-prob-code">${escapeHtml(p.short_name)}</span>
        <span class="sidebar-prob-name">${escapeHtml(p.name)}</span>
      </div>
      <div class="sidebar-prob-right">
        ${timeStr ? `<span class="timer-tag">${escapeHtml(timeStr)}</span>` : ""}
        ${badgeText ? `<span class="sidebar-prob-verdict${badgeClass}">${escapeHtml(badgeText)}</span>` : ""}
      </div>
    `;
    btn.addEventListener("click", () => selectProblem(p.problem_id));
    elements.sidebarProblemList.appendChild(btn);
  });
}

async function handleSidebarDroppedFile(file) {
  if (!file) return;
  const lower = file.name.toLowerCase();
  if (lower.endsWith(".zip")) {
    await uploadZipFile(file);
    return;
  }
  const reader = new FileReader();
  reader.onload = async (evt) => {
    const content = String(evt.target.result || "");
    if (lower.endsWith(".in") || lower.endsWith(".txt")) {
      setConsoleView("custom");
      if (elements.customStdinInput) elements.customStdinInput.value = content;
      return;
    }
    const ext = "." + lower.split(".").pop();
    let lang = state.activeLang;
    if (ext === ".py") lang = "python";
    else if (ext === ".java") lang = "java";
    else if (ext === ".cpp" || ext === ".cc" || ext === ".cxx") lang = "cpp";
    if (lang !== state.activeLang) {
      state.activeLang = lang;
      if (elements.langSelect) elements.langSelect.value = lang;
    }
    state.activeRefPath = null;
    setEditorCode(content, lang);
    await saveCodeToDisk();
    if (elements.saveIndicator) {
      elements.saveIndicator.textContent = `Dropped ${file.name}!`;
      setTimeout(() => setDirty(false), 2200);
    }
  };
  reader.readAsText(file);
}

function initDragDropLayoutAndSidebar() {
  if (elements.btnToggleNavSidebar) {
    elements.btnToggleNavSidebar.addEventListener("click", () => toggleNavSidebar());
  }
  if (elements.btnCloseNavSidebar) {
    elements.btnCloseNavSidebar.addEventListener("click", () => toggleNavSidebar(false));
  }
  if (elements.btnSidebarSwapDock) {
    elements.btnSidebarSwapDock.addEventListener("click", (e) => {
      e.stopPropagation();
      state.layout.sidebarDock = state.layout.sidebarDock === "right" ? "left" : "right";
      applyLayoutState();
    });
  }
  if (elements.btnSwapPanes) {
    elements.btnSwapPanes.addEventListener("click", () => {
      state.layout.swapPanes = !state.layout.swapPanes;
      applyLayoutState();
    });
  }
  if (elements.sidebarFilterInput) {
    elements.sidebarFilterInput.addEventListener("input", renderNavSidebar);
  }

  // 1. Drag-and-Drop Sidebar Dock (Left vs Right edge)
  let draggingPart = null;
  if (elements.sidebarDragHandle) {
    elements.sidebarDragHandle.addEventListener("dragstart", (e) => {
      draggingPart = "sidebar";
      e.dataTransfer.setData("text/plain", "sidebar");
      e.dataTransfer.effectAllowed = "move";
      if (elements.dockDropLeft) elements.dockDropLeft.style.display = "flex";
      if (elements.dockDropRight) elements.dockDropRight.style.display = "flex";
    });
    elements.sidebarDragHandle.addEventListener("dragend", () => {
      draggingPart = null;
      if (elements.dockDropLeft) elements.dockDropLeft.style.display = "none";
      if (elements.dockDropRight) elements.dockDropRight.style.display = "none";
    });
  }

  [
    { zone: elements.dockDropLeft, side: "left" },
    { zone: elements.dockDropRight, side: "right" },
  ].forEach(({ zone, side }) => {
    if (!zone) return;
    zone.addEventListener("dragover", (e) => {
      if (draggingPart !== "sidebar") return;
      e.preventDefault();
      zone.classList.add("drag-hover");
    });
    zone.addEventListener("dragleave", () => zone.classList.remove("drag-hover"));
    zone.addEventListener("drop", (e) => {
      zone.classList.remove("drag-hover");
      if (draggingPart !== "sidebar") return;
      e.preventDefault();
      state.layout.sidebarDock = side;
      applyLayoutState();
    });
  });

  // 2. Drag Statement Header <-> Editor Tabbar to Swap Sides
  if (elements.statementDragHeader) {
    elements.statementDragHeader.addEventListener("dragstart", (e) => {
      draggingPart = "statement";
      e.dataTransfer.setData("text/plain", "statement");
      e.dataTransfer.effectAllowed = "move";
    });
    elements.statementDragHeader.addEventListener("dragend", () => {
      draggingPart = null;
      if (elements.paneEditor) elements.paneEditor.classList.remove("drag-swap-hover");
    });
  }
  if (elements.editorDragHeader) {
    elements.editorDragHeader.addEventListener("dragstart", (e) => {
      draggingPart = "editor";
      e.dataTransfer.setData("text/plain", "editor");
      e.dataTransfer.effectAllowed = "move";
    });
    elements.editorDragHeader.addEventListener("dragend", () => {
      draggingPart = null;
      if (elements.panePdf) elements.panePdf.classList.remove("drag-swap-hover");
    });
  }
  if (elements.paneEditor) {
    elements.paneEditor.addEventListener("dragover", (e) => {
      if (draggingPart === "statement") {
        e.preventDefault();
        elements.paneEditor.classList.add("drag-swap-hover");
      }
    });
    elements.paneEditor.addEventListener("dragleave", () => elements.paneEditor.classList.remove("drag-swap-hover"));
    elements.paneEditor.addEventListener("drop", (e) => {
      elements.paneEditor.classList.remove("drag-swap-hover");
      if (draggingPart === "statement") {
        e.preventDefault();
        state.layout.swapPanes = !state.layout.swapPanes;
        applyLayoutState();
      }
    });
  }
  if (elements.panePdf) {
    elements.panePdf.addEventListener("dragover", (e) => {
      if (draggingPart === "editor") {
        e.preventDefault();
        elements.panePdf.classList.add("drag-swap-hover");
      }
    });
    elements.panePdf.addEventListener("dragleave", () => elements.panePdf.classList.remove("drag-swap-hover"));
    elements.panePdf.addEventListener("drop", (e) => {
      elements.panePdf.classList.remove("drag-swap-hover");
      if (draggingPart === "editor") {
        e.preventDefault();
        state.layout.swapPanes = !state.layout.swapPanes;
        applyLayoutState();
      }
    });
  }

  // 3. Drag-Drop .zip / .cpp / .py / .java / .in onto Sidebar
  if (elements.paneSidebar) {
    elements.paneSidebar.addEventListener("dragover", (e) => {
      if (e.dataTransfer && e.dataTransfer.types && e.dataTransfer.types.includes("Files")) {
        e.preventDefault();
        e.stopPropagation();
        elements.paneSidebar.classList.add("file-drag-over");
      }
    });
    elements.paneSidebar.addEventListener("dragleave", (e) => {
      if (e.relatedTarget && elements.paneSidebar.contains(e.relatedTarget)) return;
      elements.paneSidebar.classList.remove("file-drag-over");
    });
    elements.paneSidebar.addEventListener("drop", async (e) => {
      if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files.length > 0) {
        e.preventDefault();
        e.stopPropagation();
        elements.paneSidebar.classList.remove("file-drag-over");
        await handleSidebarDroppedFile(e.dataTransfer.files[0]);
      }
    });
  }

  applyLayoutState({ skipSave: true });
}

// =====================================================================
// App Entrypoint
// =====================================================================

document.addEventListener("DOMContentLoaded", async () => {
  initAuthAndLandingHandlers();
  initDragDropLayoutAndSidebar();
  initResizers();
  initTimer();
  initMobileSwitcher();
  initEventListeners();
  initMonacoEditor();
  applyTheme(state.theme, { skipSave: true });
  await fetchAuthStatus();
  await fetchToolchainStatus();
  await loadContestsList(state.activeContestId);
  await loadPracticeSettings();
  refreshIcons();
});
