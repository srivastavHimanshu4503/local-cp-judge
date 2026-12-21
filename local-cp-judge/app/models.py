from __future__ import annotations

from enum import Enum
from typing import Any, Optional
from pydantic import BaseModel, ConfigDict, Field


class Verdict(str, Enum):
    """Competitive programming test case / overall judge verdicts."""
    AC = "AC"    # Accepted
    WA = "WA"    # Wrong Answer
    TLE = "TLE"  # Time Limit Exceeded
    MLE = "MLE"  # Memory Limit Exceeded
    RE = "RE"    # Runtime Error
    CE = "CE"    # Compilation Error


class SupportedLang(str, Enum):
    """Supported programming languages."""
    PYTHON = "python"
    JAVA = "java"
    CPP = "cpp"


class TestSuite(str, Enum):
    """Test suite selection."""
    SAMPLE = "sample"
    SECRET = "secret"
    ALL = "all"


class TestCaseInfo(BaseModel):
    """Metadata for an indexed test case file pair (.in, .ans, .desc)."""
    model_config = ConfigDict(populate_by_name=True)

    name: str = Field(description="Test case identifier, e.g. 'sample/1' or 'secret/01-len1-equal'")
    suite: str = Field(description="Suite classification: 'sample' or 'secret'")
    in_path: str = Field(description="Absolute path to .in input file")
    ans_path: str = Field(description="Absolute path to .ans expected output file")
    desc_path: Optional[str] = Field(default=None, description="Absolute path to .desc file if present")
    description: str = Field(default="", description="Human-readable test case summary from .desc")
    input_size_bytes: int = Field(default=0, description="Size of the .in file in bytes")


class ProblemMeta(BaseModel):
    """Complete problem metadata parsed from DOMjudge contest archive."""
    model_config = ConfigDict(populate_by_name=True)

    problem_id: str = Field(description="Problem folder name, e.g. 'A-anagram-check'")
    short_name: str = Field(description="Problem letter/code, e.g. 'A'")
    name: str = Field(description="Problem title, e.g. 'Anagram Check'")
    time_limit_sec: float = Field(default=2.0, description="Time limit in seconds (from domjudge-problem.ini)")
    memory_limit_mb: int = Field(default=1024, description="Memory limit in MB (from problem.yaml)")
    color: str = Field(default="#2c4a7a", description="Problem color code (hex string, e.g. '#2c4a7a')")
    has_pdf: bool = Field(default=False, description="Whether problem.pdf exists for viewing")
    has_statement: bool = Field(default=False, description="Whether problem statement (PDF or HTML) exists")
    statement_type: str = Field(default="pdf", description="Statement format: 'pdf', 'html', or 'none'")
    sample_count: int = Field(default=0, description="Number of sample test cases")
    secret_count: int = Field(default=0, description="Number of secret test cases")
    workspace_dir: str = Field(default="", description="Absolute path to the local problem workspace directory")
    files: dict[str, str] = Field(
        default_factory=dict,
        description="Map of language identifier ('python', 'java') to absolute source file path on disk"
    )
    reference_submissions: dict[str, list[str]] = Field(
        default_factory=dict,
        description="Catalog of reference submissions by category: 'accepted', 'wrong_answer', 'time_limit_exceeded'"
    )
    source_contest_id: Optional[str] = Field(
        default=None,
        description="Original contest slug if this problem belongs to a mockup contest"
    )
    source_contest_title: Optional[str] = Field(
        default=None,
        description="Original contest display title if this problem belongs to a mockup contest"
    )
    source_problem_id: Optional[str] = Field(
        default=None,
        description="Original problem folder ID if this problem belongs to a mockup contest"
    )
    is_practice: bool = Field(
        default=False,
        description="True if this problem originates from a linked local CP practice folder"
    )
    practice_root: Optional[str] = Field(
        default=None,
        description="Linked root practice directory path on disk"
    )
    source_file_map: dict[str, str] = Field(
        default_factory=dict,
        description="Read-only map of language ('cpp'/'python'/'java') to original source file on disk"
    )
    default_lang: Optional[str] = Field(
        default=None,
        description="Preferred initial language when opening this problem (e.g. 'cpp' or 'python')"
    )
    platform: str = Field(
        default="domjudge",
        description="Problem origin platform: 'domjudge', 'codeforces', 'cses', or 'local'"
    )
    external_url: Optional[str] = Field(
        default=None,
        description="External problem URL (e.g. Codeforces or CSES problemset page)"
    )
    rating: Optional[int] = Field(
        default=None,
        description="Problem difficulty rating (e.g. 800, 900) if available"
    )
    tags: list[str] = Field(
        default_factory=list,
        description="Algorithm/topic tags associated with this problem"
    )
    cf_contest_id: Optional[str] = Field(default=None, description="Codeforces contest ID, e.g. '1904'")
    cf_index: Optional[str] = Field(default=None, description="Codeforces problem index, e.g. 'A'")
    cf_submit_url: Optional[str] = Field(default=None, description="Direct submission URL on external judge")
    has_cached_statement: bool = Field(default=False, description="True if full HTML statement is cached locally")
    validation_mode: str = Field(
        default="default",
        description="Parsed validation mode: 'default', 'float', 'tokens', 'custom', or 'interactive'"
    )
    float_abs_tol: Optional[float] = Field(
        default=None,
        description="Absolute floating-point tolerance parsed from problem.yaml"
    )
    float_rel_tol: Optional[float] = Field(
        default=None,
        description="Relative floating-point tolerance parsed from problem.yaml"
    )
    case_sensitive: bool = Field(default=True, description="Whether comparison is case-sensitive")
    has_bundled_validator: bool = Field(
        default=False,
        description="True if problem archive ships output_validators/ files"
    )
    bundled_validator_files: list[str] = Field(
        default_factory=list,
        description="Relative paths under output_validators/ (read-only preview until imported)"
    )


class ContestMeta(BaseModel):
    """Metadata for an extracted contest or linked practice folder sheet."""
    model_config = ConfigDict(populate_by_name=True)

    contest_id: str = Field(description="Contest or sheet slug identifier")
    title: str = Field(description="Human-readable contest or sheet title")
    created_at: str = Field(description="Extraction or scan timestamp (ISO 8601 string)")
    is_practice: bool = Field(default=False, description="True if indexed from a linked CP practice folder")
    practice_root: Optional[str] = Field(default=None, description="Linked practice root folder path")
    sheet_path: Optional[str] = Field(default=None, description="Original sheet folder path on disk")
    problems: list[ProblemMeta] = Field(default_factory=list, description="Ordered list of contest/sheet problems")


class CodeUpdateRequest(BaseModel):
    """Payload to update local source file on disk."""
    model_config = ConfigDict(populate_by_name=True)

    lang: str = Field(description="Target language: 'python' or 'java'")
    code: str = Field(description="Full source code text to persist to disk")


class CodeResponse(BaseModel):
    """Response containing source code read from disk."""
    model_config = ConfigDict(populate_by_name=True)

    lang: str = Field(description="Language identifier")
    code: str = Field(description="Source code content")
    file_path: str = Field(description="Absolute path to the source file on disk")
    last_modified: float = Field(description="Last modified POSIX timestamp of the file")
    is_reference: bool = Field(default=False, description="True if this is a read-only reference submission")


class ChecklistPayload(BaseModel):
    """Persistent contest and problem completion checklist."""
    model_config = ConfigDict(populate_by_name=True)

    contests: dict[str, Any] = Field(
        default_factory=dict,
        description="Map of contest_id to problem completion states and completed_at timestamp"
    )
    updated_at: Optional[int] = Field(default=None, description="Last client update epoch ms")


class OfficialSolutionItem(BaseModel):
    """Official accepted solution entry for Practice Mode Solutions tab."""
    model_config = ConfigDict(populate_by_name=True)

    lang: str = Field(description="Normalized language: 'python' or 'java'")
    filename: str = Field(description="Solution filename under submissions/accepted/")
    ref_path: str = Field(description="Relative reference path, e.g. 'accepted/Main.java'")
    code: str = Field(description="Full solution source code")
    is_primary: bool = Field(default=False, description="True if selected as default solution for this language")


class ProblemSolutionsResponse(BaseModel):
    """Catalog of official accepted Python, Java, and C++ solutions for a problem."""
    model_config = ConfigDict(populate_by_name=True)

    contest_id: str = Field(description="Contest or sheet identifier")
    problem_id: str = Field(description="Problem identifier")
    python: list[OfficialSolutionItem] = Field(default_factory=list, description="Accepted Python solutions")
    java: list[OfficialSolutionItem] = Field(default_factory=list, description="Accepted Java solutions")
    cpp: list[OfficialSolutionItem] = Field(default_factory=list, description="Accepted C++ solutions")


class OpenExternalRequest(BaseModel):
    """Request to launch VS Code or Windows File Explorer."""
    model_config = ConfigDict(populate_by_name=True)

    target: str = Field(description="External target to open: 'vscode' or 'explorer'")
    lang: Optional[str] = Field(default=None, description="Optional active language to focus in editor")


class JudgeRunRequest(BaseModel):
    """Request to run problem judging suite (SSE streaming endpoint)."""
    model_config = ConfigDict(populate_by_name=True)

    contest_id: str = Field(description="Contest identifier")
    problem_id: str = Field(description="Problem identifier")
    lang: str = Field(description="Language to judge: 'python' or 'java'")
    suite: str = Field(default="sample", description="Test suite to run: 'sample' or 'all'")
    ref_submission: Optional[str] = Field(
        default=None,
        description="Optional relative path to reference submission to judge instead of user workspace code"
    )
    fail_fast: bool = Field(default=False, description="Stop immediately on the first failed test case")
    compare_mode: Optional[str] = Field(
        default=None,
        description="Optional comparator override: 'auto', 'exact', 'tokens', 'float_1e6', 'float_1e9', 'custom', or 'interactive'"
    )
    float_tolerance: Optional[float] = Field(
        default=None,
        ge=0.0,
        le=1.0,
        description="Optional explicit absolute/relative float tolerance"
    )


class CustomRunRequest(BaseModel):
    """Request to execute user code against custom input."""
    model_config = ConfigDict(populate_by_name=True)

    contest_id: str = Field(description="Contest identifier")
    problem_id: str = Field(description="Problem identifier")
    lang: str = Field(description="Language to run: 'python' or 'java'")
    custom_input: str = Field(default="", description="Arbitrary custom stdin text")
    ref_submission: Optional[str] = Field(
        default=None,
        description="Optional relative path to reference submission to execute"
    )


class CustomTestCaseCreate(BaseModel):
    """Request to persist a user testcase on disk."""
    model_config = ConfigDict(populate_by_name=True)

    name: str = Field(description="Custom testcase identifier or label")
    input_text: str = Field(description="Standard input content")
    expected_text: Optional[str] = Field(default="", description="Expected answer content")


class CustomTestCaseItem(BaseModel):
    """Metadata for a saved custom testcase."""
    model_config = ConfigDict(populate_by_name=True)

    name: str = Field(description="Testcase name")
    input_text: str = Field(description="Input content preview")
    expected_text: str = Field(default="", description="Expected content preview")


class SampleTestCaseItem(BaseModel):
    """Metadata and editable content for a canonical sample testcase (with optional session override)."""
    model_config = ConfigDict(populate_by_name=True)

    name: str = Field(description="Sample testcase stem, e.g. '1' or '01-sample'")
    test_name: str = Field(description="Full test identifier, e.g. 'sample/1'")
    input_text: str = Field(default="", description="Standard input text")
    expected_text: str = Field(default="", description="Expected output text")
    description: str = Field(default="", description="Optional sample description from .desc")
    is_edited: bool = Field(default=False, description="True if overridden in the user's current session")
    is_truncated: bool = Field(default=False, description="True if file exceeds editable size limit")


class SampleTestCaseUpdate(BaseModel):
    """Payload to update an existing sample testcase override for the active session."""
    model_config = ConfigDict(populate_by_name=True)

    input_text: str = Field(default="", description="Updated standard input content")
    expected_text: str = Field(default="", description="Updated expected output content")


class GeneratorConfigResponse(BaseModel):
    """Per-problem isolated custom stress-test generator script state."""
    model_config = ConfigDict(populate_by_name=True)

    lang: str = Field(default="python")
    code: str = Field(default="")
    enabled: bool = Field(default=False)


class GeneratorUpdateRequest(BaseModel):
    """Payload to save/enable an isolated user stress-test generator script."""
    model_config = ConfigDict(populate_by_name=True)

    lang: str = Field(default="python")
    code: str = Field(default="")
    enabled: bool = Field(default=True)


class StressTestRequest(BaseModel):
    """Request to run randomized differential testing against a reference brute-force solution."""
    model_config = ConfigDict(populate_by_name=True)

    contest_id: str = Field(description="Contest identifier")
    problem_id: str = Field(description="Problem identifier")
    lang: str = Field(default="python", description="Language of optimal solution to test")
    brute_ref: Optional[str] = Field(default=None, description="Reference brute-force submission path")
    max_iterations: int = Field(default=50, description="Maximum randomized iterations to execute")
    compare_mode: Optional[str] = Field(default=None, description="Optional compare mode override ('auto', 'exact', 'tokens', 'float_1e6', 'float_1e9', 'custom', 'interactive')")
    float_tolerance: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    use_generator: bool = Field(default=True, description="Use saved custom generator if enabled")
    seed: Optional[int] = Field(default=None, description="Optional base seed for reproducible counterexamples")


class StressTestResult(BaseModel):
    """Outcome of automated differential stress testing."""
    model_config = ConfigDict(populate_by_name=True)

    status: str = Field(description="'mismatch', 'passed', or 'error'")
    iteration: int = Field(default=0, description="Iteration count reached")
    input_text: Optional[str] = Field(default=None, description="Discrepant input content")
    actual_output: Optional[str] = Field(default=None, description="User solution output")
    expected_output: Optional[str] = Field(default=None, description="Brute-force reference output")
    diff_message: Optional[str] = Field(default=None, description="Explanation of discrepancy")
    message: Optional[str] = Field(default=None, description="Human-readable summary status")
    seed: Optional[int] = Field(default=None, description="Seed used for this run or failing iteration")
    generator_used: str = Field(default="", description="Generator label, e.g. 'builtin' or 'custom (python)'")
    compare_mode: str = Field(default="", description="Effective compare mode used")
    interaction_transcript: str = Field(default="", description="Bounded interactive protocol transcript if applicable")


class TestCaseResult(BaseModel):
    """Result of running a single test case against user or reference solution."""
    model_config = ConfigDict(populate_by_name=True)

    test_name: str = Field(description="Test case name, e.g. 'sample/1' or 'secret/10-small-all-traps'")
    suite: str = Field(description="Suite classification: 'sample' or 'secret'")
    description: str = Field(default="", description="Description from .desc if available")
    verdict: str = Field(description="Judge verdict: 'AC', 'WA', 'TLE', 'MLE', 'RE', or 'CE'")
    time_ms: float = Field(default=0.0, description="Wall-clock execution time in milliseconds")
    memory_mb: float = Field(default=0.0, description="Peak RSS memory consumption in megabytes")
    input_size_bytes: int = Field(default=0, description="Input file size in bytes")
    input_preview: str = Field(default="", description="Truncated preview of standard input (max 500 chars)")
    expected_preview: str = Field(default="", description="Truncated preview of expected answer (max 500 chars)")
    actual_preview: str = Field(default="", description="Truncated preview of actual stdout (max 500 chars)")
    stderr_preview: str = Field(default="", description="Truncated preview of stderr output if any")
    diff_message: str = Field(default="", description="Detailed comparison summary or mismatch diagnostic")
    interaction_transcript: str = Field(
        default="",
        description="Bounded preview of [I->S] / [S->I] protocol turns for interactive problems"
    )


class CustomRunResult(BaseModel):
    """Result of running code against custom input."""
    model_config = ConfigDict(populate_by_name=True)

    verdict: str = Field(description="Execution verdict: 'AC', 'TLE', 'MLE', 'RE', or 'CE'")
    time_ms: float = Field(default=0.0, description="Wall-clock execution time in milliseconds")
    memory_mb: float = Field(default=0.0, description="Peak RSS memory consumption in megabytes")
    stdout_preview: str = Field(default="", description="Program standard output")
    stderr_preview: str = Field(default="", description="Program standard error output")
    exit_code: int = Field(default=0, description="Process return code")


class CompileResult(BaseModel):
    """Result of compilation / syntax verification step."""
    model_config = ConfigDict(populate_by_name=True)

    success: bool = Field(description="True if compilation succeeded without errors")
    run_cmd: list[str] = Field(default_factory=list, description="Resolved executable command list to run test cases")
    error: str = Field(default="", description="Compiler or syntax checker diagnostic error output")
    binary_path: Optional[str] = Field(default=None, description="Path to generated executable binary or class")
    compile_time_ms: float = Field(default=0.0, description="Time taken to compile in milliseconds")


class JudgeSummary(BaseModel):
    """Final summary emitted at the conclusion of a judging run."""
    model_config = ConfigDict(populate_by_name=True)

    contest_id: str = Field(description="Contest identifier")
    problem_id: str = Field(description="Problem identifier")
    lang: str = Field(description="Tested language")
    suite: str = Field(description="Executed test suite ('sample' or 'all')")
    total: int = Field(description="Total number of test cases executed")
    passed: int = Field(description="Number of test cases with AC verdict")
    overall_verdict: str = Field(description="Overall verdict ('AC' if all passed, else first failing verdict)")
    max_time_ms: float = Field(default=0.0, description="Maximum execution time across all executed tests in ms")
    max_memory_mb: float = Field(default=0.0, description="Maximum peak RSS memory across all executed tests in MB")


class SystemStatus(BaseModel):
    """System toolchain diagnostic information and active workspace root."""
    model_config = ConfigDict(populate_by_name=True)

    compilers: dict[str, dict[str, Any]] = Field(
        default_factory=dict,
        description="Toolchain status map for 'python' and 'java' with availability and version details"
    )
    workspace_root: str = Field(default="", description="Absolute path to the active workspaces directory")
    os_name: str = Field(default="nt", description="Operating system identifier ('nt' for Windows)")
    linked_practice_count: int = Field(default=0, description="Number of linked local CP practice folders")


class AppConfig(BaseModel):
    """Application configuration schema mapping to config.json."""
    model_config = ConfigDict(populate_by_name=True)

    host: str = Field(default="127.0.0.1", description="Server listen host")
    port: int = Field(default=8080, description="Server listen port")
    cpp_cmd: str = Field(default="g++", description="C++ compiler binary or command")
    cpp_std: str = Field(default="-std=c++20", description="C++ language standard flag")
    python_cmd: str = Field(default="python", description="Python interpreter command")
    javac_cmd: str = Field(default="javac", description="Java compiler binary or command")
    java_cmd: str = Field(default="java", description="Java runtime launcher command")
    max_preview_bytes: int = Field(default=500, description="Maximum bytes for input/output previews")
    default_time_limit_sec: float = Field(default=2.0, description="Fallback time limit if omitted in contest archive")
    default_memory_limit_mb: int = Field(default=1024, description="Fallback memory limit if omitted in archive")
    max_concurrent_runs: int = Field(default=2, ge=1, le=16, description="Max simultaneous judge/stress/custom executions")
    offline_mode: bool = Field(default=False, description="When true, disables outbound HTTP calls to external judges")


class LinkedPracticeFolderItem(BaseModel):
    """Summary of a linked local CP practice folder root."""
    model_config = ConfigDict(populate_by_name=True)

    path: str = Field(description="Absolute path to linked practice folder on disk")
    label: str = Field(description="Display name for the practice root")
    exists: bool = Field(default=True, description="True if folder currently exists on disk")
    sheet_count: int = Field(default=0, description="Number of discovered practice sheets")
    problem_count: int = Field(default=0, description="Total problems indexed under this folder")


class LinkPracticeFolderRequest(BaseModel):
    """Request payload to link or unlink a local CP practice root directory."""
    model_config = ConfigDict(populate_by_name=True)

    path: str = Field(description="Local directory path on disk (e.g. '~/cp-practice' or 'C:\\\\Users\\\\you\\\\CP-Practice')")


class ResetWorkspaceRequest(BaseModel):
    """Request to reset a user workspace file either to original read-only file or blank starter template."""
    model_config = ConfigDict(populate_by_name=True)

    lang: str = Field(description="Target language: 'python', 'java', or 'cpp'")
    mode: str = Field(default="blank", description="'blank' for clean starter template, 'original' to restore copy from source folder")


class FetchStatementResult(BaseModel):
    """Result of enriching or fetching external statement/metadata for a practice problem."""
    model_config = ConfigDict(populate_by_name=True)

    success: bool = Field(default=False)
    enriched_metadata: bool = Field(default=False)
    statement_fetched: bool = Field(default=False)
    samples_added: int = Field(default=0)
    cf_blocked: bool = Field(default=False)
    message: str = Field(default="")
    problem: Optional[ProblemMeta] = Field(default=None)


class PracticeSettings(BaseModel):
    """Persistent user preferences for local CP practice integration."""
    model_config = ConfigDict(populate_by_name=True)

    cf_handle: str = Field(default="", description="Codeforces handle for tracking accepted submissions")


class ImportStatementSample(BaseModel):
    input: str = Field(default="")
    output: str = Field(default="")


class ImportStatementRequest(BaseModel):
    """Payload to import a question statement & sample tests from browser bookmarklet or pasted text."""
    model_config = ConfigDict(populate_by_name=True)

    contest_id: Optional[str] = Field(default=None)
    problem_id: Optional[str] = Field(default=None)
    url: Optional[str] = Field(default=None)
    title: Optional[str] = Field(default=None)
    statement_html: Optional[str] = Field(default=None)
    raw_text: Optional[str] = Field(default=None)
    samples: list[ImportStatementSample] = Field(default_factory=list)


class CfSolvedProblemItem(BaseModel):
    contest_id: str
    problem_id: str
    cf_key: str
    submission_id: int
    submission_url: str
    lang: str = ""
    time_consumed_ms: int = 0
    memory_consumed_kb: int = 0


class CfVerdictSyncResponse(BaseModel):
    success: bool = Field(default=False)
    handle: str = Field(default="")
    total_cf_solved_keys: int = Field(default=0)
    matched_problems: list[CfSolvedProblemItem] = Field(default_factory=list)
    message: str = Field(default="")


class SubmissionRecord(BaseModel):
    """Persisted submission run record stored inside the user's isolated workspace."""
    model_config = ConfigDict(populate_by_name=True)

    id: str
    timestamp: int
    kind: str = Field(default="Submission")
    suite: str = Field(default="all")
    lang: str = Field(default="python")
    verdict: str = Field(default="WA")
    passed: int = Field(default=0)
    total: int = Field(default=0)
    maxTimeMs: float = Field(default=0.0)
    maxMemoryMb: float = Field(default=0.0)
    compileError: str = Field(default="")
    results: list[dict[str, Any]] = Field(default_factory=list)
    code: str = Field(default="")
    isReference: bool = Field(default=False)


class ProblemHistoryResponse(BaseModel):
    """Complete per-problem persisted submission history and saved AC code snapshots."""
    model_config = ConfigDict(populate_by_name=True)

    contest_id: str
    problem_id: str
    entries: list[SubmissionRecord] = Field(default_factory=list)
    accepted_code: dict[str, str] = Field(default_factory=dict)
    accepted_meta: dict[str, dict[str, Any]] = Field(default_factory=dict)


class AuthSignupRequest(BaseModel):
    username: str
    password: str
    display_name: str = Field(default="")
    migrate_guest_session_id: Optional[str] = Field(default=None)
    initial_state: Optional[dict[str, Any]] = Field(default=None)


class AuthLoginRequest(BaseModel):
    username: str
    password: str


class AuthUserInfo(BaseModel):
    user_id: str
    username: str
    display_name: str
    created_at: int = 0
    last_login_at: int = 0
    accepted_problems: int = 0
    submissions_count: int = 0


class AuthStatusResponse(BaseModel):
    authenticated: bool = False
    user: Optional[AuthUserInfo] = None
    effective_scope_id: Optional[str] = None
    migrated_guest_data: bool = False
    user_state: dict[str, Any] = Field(default_factory=dict)


class CheckerConfigResponse(BaseModel):
    """Per-problem isolated custom checker / interactive interactor state & bundled validator previews."""
    model_config = ConfigDict(populate_by_name=True)

    mode: str = Field(default="checker", description="'checker' (output validator) or 'interactive' (bidirectional interactor)")
    lang: str = Field(default="python")
    code: str = Field(default="")
    enabled: bool = Field(default=False)
    convention: str = Field(default="standard", description="'standard' (exit 0=AC) or 'domjudge' (exit 42=AC,43=WA)")
    bundled_files: list[dict[str, str]] = Field(default_factory=list)


class CheckerUpdateRequest(BaseModel):
    """Payload to save/enable an isolated user custom checker or interactive interactor script."""
    model_config = ConfigDict(populate_by_name=True)

    mode: str = Field(default="checker", description="'checker' or 'interactive'")
    lang: str = Field(default="python")
    code: str = Field(default="")
    enabled: bool = Field(default=True)
    convention: str = Field(default="standard")


class UserStatePayload(BaseModel):
    theme: Optional[str] = None
    layout: Optional[dict[str, Any]] = None
    timers: Optional[dict[str, Any]] = None
    problem_statuses: Optional[dict[str, Any]] = None
    preferences: Optional[dict[str, Any]] = None
    reviews: Optional[dict[str, Any]] = None
    cf_handle: Optional[str] = None
    updated_at: Optional[int] = None


class SnippetItem(BaseModel):
    """Saved custom competitive programming code snippet stored per user."""
    model_config = ConfigDict(populate_by_name=True)

    id: str
    title: str
    lang: str
    category: str = Field(default="Custom")
    code: str
    updated_at: int = 0


class SnippetUpsertRequest(BaseModel):
    """Payload to create or update a custom CP code snippet."""
    model_config = ConfigDict(populate_by_name=True)

    title: str
    lang: str
    category: str = Field(default="Custom")
    code: str


class SnippetListResponse(BaseModel):
    """List of caller's saved custom snippets with capacity metadata."""
    model_config = ConfigDict(populate_by_name=True)

    snippets: list[SnippetItem] = Field(default_factory=list)
    max_snippets: int = 100


class AnalyticsOverview(BaseModel):
    """High-level KPI summary across all contests, practice sheets, submissions, and SM-2 queue."""
    model_config = ConfigDict(populate_by_name=True)

    solved_count: int = 0
    total_problems: int = 0
    total_attempts: int = 0
    ac_attempts: int = 0
    accuracy_pct: float = 0.0
    median_solve_sec: Optional[float] = None
    due_now_count: int = 0
    scheduled_reviews: int = 0
    avg_ease_factor: Optional[float] = None


class AnalyticsTopicRow(BaseModel):
    """Aggregated mastery and weakness metrics for a single problem tag."""
    model_config = ConfigDict(populate_by_name=True)

    tag: str
    solved: int = 0
    total: int = 0
    attempts: int = 0
    ac_attempts: int = 0
    accuracy_pct: Optional[float] = None
    median_solve_sec: Optional[float] = None
    avg_ease_factor: Optional[float] = None
    due_count: int = 0
    weakness_score: float = 0.0
    sample_contest_id: str = ""
    sample_problem_id: str = ""
    sample_label: str = ""


class AnalyticsRatingRow(BaseModel):
    """Aggregated metrics bucketed by problem difficulty rating."""
    model_config = ConfigDict(populate_by_name=True)

    label: str
    rating_sort: int = 999999
    solved: int = 0
    total: int = 0
    attempts: int = 0
    ac_attempts: int = 0
    accuracy_pct: Optional[float] = None


class AnalyticsLangRow(BaseModel):
    """Submission accuracy breakdown by programming language."""
    model_config = ConfigDict(populate_by_name=True)

    lang: str
    attempts: int = 0
    ac_attempts: int = 0
    accuracy_pct: float = 0.0


class AnalyticsDayBucket(BaseModel):
    """Daily time-series bucket for submission activity or SM-2 review forecast."""
    model_config = ConfigDict(populate_by_name=True)

    label: str
    date_iso: str = ""
    total: int = 0
    ac: int = 0


class AnalyticsResponse(BaseModel):
    """Complete per-user Topic & SM-2 Analytics payload returned by GET /api/analytics."""
    model_config = ConfigDict(populate_by_name=True)

    overview: AnalyticsOverview = Field(default_factory=AnalyticsOverview)
    verdict_counts: dict[str, int] = Field(default_factory=dict)
    topics: list[AnalyticsTopicRow] = Field(default_factory=list)
    ratings: list[AnalyticsRatingRow] = Field(default_factory=list)
    languages: list[AnalyticsLangRow] = Field(default_factory=list)
    review_forecast: list[AnalyticsDayBucket] = Field(default_factory=list)
    activity_14d: list[AnalyticsDayBucket] = Field(default_factory=list)
    generated_at_ms: int = 0
