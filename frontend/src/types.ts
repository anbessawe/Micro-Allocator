import type { CadenceValue } from "@/lib/format";

export interface User {
  authenticated: boolean;
  username: string;
  configured: boolean;
}

export interface Buckets {
  principal: string;
  net_taxable: string;
  tax_escrow: string;
  safe_to_pocket: string;
  unrealized: string;
}

export interface ScorecardPoint {
  month: string;
  principal_floor: string;
  expected_target: string;
  blind_voo: string;
  actual_after_tax_net: string;
}

export interface Scorecard {
  verdict: string;
  exit_signal: string | null;
  actual_net: string;
  blind_voo: string;
  monthly: ScorecardPoint[];
}

export interface PositionView {
  ticker: string;
  engine: string;
  shares: string;
  basis: string;
  stop_price: string | null;
  price: string | null;
  current_value: string | null;
  unrealized: string | null;
}

export interface EngineBalance {
  engine: string;
  cash: string;
}

export interface WashLock {
  ticker: string;
  unlock_date: string;
  active: boolean;
}

export interface LedgerEntry {
  id: number;
  ts: string;
  kind: string;
  ticker: string;
  engine: string;
  usd: string;
  shares: string;
  pnl: string;
  ref_id: string;
}

export interface DashboardConfig {
  splits: Record<string, string>;
  core_weights: Record<string, string>;
  min_order: string;
  tax_rate: string;
  monthly_deposit: string;
  shield_ticker: string;
  watchlist: string[];
  radar_etf: string;
  income_ticker: string;
  bear_core_dip: boolean;
  core_rotation: boolean;
}

export interface DashboardData {
  mode: "paper" | "live" | "off";
  paused: boolean;
  regime: string;
  buckets: Buckets;
  scorecard: Scorecard;
  positions: PositionView[];
  engine_balances: EngineBalance[];
  wash_locks: WashLock[];
  recent_ledger: LedgerEntry[];
  price_warnings: string[];
  config: DashboardConfig;
}

export type TradingMode = "paper" | "live" | "off";

export interface TradingModeResponse {
  mode: TradingMode;
  ledger_reset: boolean;
}

export type BucketValue = "deposit" | "payment" | "loan";

export interface Category {
  id: number;
  name: string;
  description: string;
  is_income: boolean;
  /** S2 third sign class: inter-account money movement (card payments,
   *  internal transfers). Sign-agnostic; excluded from the income/
   *  payment reports. Optional so locally-built fixtures stay valid. */
  is_transfer?: boolean;
  /** §12.7c sign-mismatch sink: sign-agnostic category (the seeded
   *  ``Refund``) — a refund is money back INTO the card, so it accepts
   *  either row sign and counts as income in the reports. Optional so
   *  locally-built fixtures stay valid. */
  sign_agnostic?: boolean;
  /** §12.7zo: the category's main bucket (``deposit``/``payment``/
   *  ``loan``) — the relatedness grouping the import pipeline tags
   *  transactions with. Optional so locally-built fixtures stay valid;
   *  the API always sends it (defaults to ``"payment"``). */
  bucket?: BucketValue;
  parent_category: string | null;
  /** Exact-name row count summed across transactions, merchant rules and
   *  recurring entries (``GET /api/tracker/categories``; 0 for locally
   *  built fixtures). */
  usage_count: number;
}

export interface Transaction {
  id: number;
  date: string;
  description: string;
  amount: string;
  category: string;
  subcategory: string;
  is_child_support: boolean;
  source: string;
  notes: string;
  /** S2: the Transfer row this leg belongs to (null when unpaired). */
  transfer_pair_id?: number | null;
  /** S2: leg direction within a transfer pair (``inflow``/``outflow``/
   *  ``transfer``); null for non-transfer rows. */
  direction?: string | null;
  /** S3: the account this transaction binds to (null until bound). */
  account_id?: number | null;
  /** S4: the income source this deposit belongs to (null → Unassigned). */
  source_id?: number | null;
  /** §12.7zo: the import-time bucket tag (``deposit``/``payment``/
   *  ``loan``); null when nothing identified a bucket at commit. */
  bucket?: BucketValue | null;
  /** §12.7zxs: the deterministic import-hash column (null for manual
   *  entries) — the CSV/commit dedupe key. */
  import_hash?: string | null;
  /** §12.7zxs: the owning import batch (null for manual entries) — the
   *  grid's Batch column joins it to ``/api/imports/batches``. */
  import_batch_id?: number | null;
  /** §12.7zvv: the financial institution this row belongs to (the stamped
   *  FK — the bound account's institution, else the import-label
   *  institution); null for manual rows until bound/backfilled. */
  financial_institution_id?: number | null;
  /** §12.7zxs: the row's audit timestamp — the grid's Recorded column. */
  created_at?: string;
  /** §12.7zvv: the last-edit timestamp (the grid's Audit column —
   *  "Imported … · edited …"); null until the row is first edited. */
  updated_at?: string | null;
  /** §12.7zzz14: the row's WORLD — the tab-membership label
   *  (``Incomes``/``Payments``/``Loans``/``Mortgages``/``Refunds``/
   *  ``Transfers``), computed SERVER-SIDE (``classify.world_for``); the
   *  grid's view tabs filter on it. Absent on a response that predates
   *  the server-side derivation. */
  destination?: string | null;
}

/**
 * PUT /api/tracker/transactions/{id} body — the full editable surface.
 * Every field is required except the nullables (the UI pre-fills all of
 * them from the row being edited); ``date`` is an ISO datetime string.
 */
export interface TransactionUpdate {
  date: string;
  description: string;
  amount: string;
  category: string;
  subcategory: string;
  is_child_support: boolean;
  source: string;
  notes: string;
  account_id: number | null;
  source_id: number | null;
  /** §12.7zxk: the direction bucket tag; null clears it. Required — the
   *  PUT is a full-row replace, so every payload site pre-fills it from
   *  the row (omitting it would null an imported bucket). */
  bucket: BucketValue | null;
}

export interface RecurringEntry {
  id: number;
  kind: "income" | "payment";
  description: string;
  category: string;
  amount: string;
  start_date: string;
  duration_months: number;
  cadence: CadenceValue;
  notes: string;
  /** S3: the account this schedule pays into/from (null until bound). */
  account_id?: number | null;
}

export interface RecurringSuggestion {
  kind: "income" | "payment";
  description: string;
  category: string;
  amount: string;
  start_date: string;
  cadence: CadenceValue;
  occurrence_count: number;
  months_covered: number;
  existing: boolean;
}

export interface RecurringSuggestionsResponse {
  suggestions: RecurringSuggestion[];
  window_months: number;
  min_occurrences: number;
}

export interface RecurringScenarioEntry {
  amount: string;
  start_date: string;
  duration_months: number;
  /** Omitted when ``"monthly"`` so the backend applies its default. */
  cadence?: CadenceValue;
}

/* ----------------------------- Section settings ---------------------------- */

export interface OverallSettings {
  forecast_months: number;
  savings_target_percent: string;
  starting_cash: string;
  sweep_surplus: boolean;
}

export interface InvestmentsSettings {
  expected_annual_return: string;
  monthly_deposit: string;
  tax_rate: string;
  dividend_yield: string;
  dividend_tax_rate: string;
  return_convention: "nominal" | "effective";
  min_order: string;
  forecast_months: number;
  contribution_months: number;
  splits: Record<string, string>;
  core_weights: Record<string, string>;
  shield_ticker: string;
  watchlist: string[];
  radar_etf: string;
  income_ticker: string;
  bear_core_dip: boolean;
  core_rotation: boolean;
  rotation_floor: string;
  /** Slice B: the emergency-reserve floor the invest advisor protects. */
  emergency_reserve: string;
}

export interface IncomesSettings {
  forecast_months: number;
  history_months: number;
  monthly_growth_percent: string;
  recurring_monthly_income: string;
}

export interface PaymentsSettings {
  forecast_months: number;
  history_months: number;
  monthly_inflation_percent: string;
  recurring_monthly_payments: string;
  /** §11.8: monthly budget targets per payment category (decimal strings). */
  budget_targets: Record<string, string>;
}

export interface BudgetStatusRow {
  category: string;
  target: string;
  /** Mean monthly spend over the window (decimal string). */
  actual: string;
  /** actual − target; positive = over budget (decimal string). */
  delta: string;
  over: boolean;
}

export interface BudgetStatusResponse {
  /** Trailing calendar months the actuals cover (this month included). */
  months: number;
  rows: BudgetStatusRow[];
  total_target: string;
  total_actual: string;
}

/* ------------------------------- Overall ---------------------------------- */

export interface MonthlyCashFlowPoint {
  month: string;
  income: string;
  payments: string;
  net: string;
}

export interface OverallReport {
  period_start: string;
  period_end: string;
  total_income: string;
  total_payments: string;
  net_cash_flow: string;
  total_resources: string;
  free_cash_flow: string;
  savings_rate: string;
  health_score: number;
  savings_target_percent: string;
  investment_value: string;
  investment_principal: string;
  investment_unrealized: string;
  investment_tax_escrow: string;
  safe_to_pocket: string;
  investment_contributions: string;
  investment_payouts: string;
  net_worth: string;
  /** §12.7zh: recorded bank cash (asset accounts' stored balances). */
  cash_balance: string;
  /** ``net_worth + cash_balance`` — the headline including real money. */
  net_worth_incl_cash: string;
  child_support_paid: string;
  mortgage_paid: string;
  income_by_category: Record<string, string>;
  income_percentages: Record<string, string>;
  payments_by_category: Record<string, string>;
  payment_percentages: Record<string, string>;
  monthly_cash_flow: MonthlyCashFlowPoint[];
  recent_ledger: LedgerEntry[];
  scorecard_verdict: string;
  scorecard_exit_signal: string | null;
  mode: "paper" | "live" | "off";
  paused: boolean;
  price_warnings: string[];
}

export interface OverallForecastPoint {
  month: string;
  projected_income: string;
  projected_payments: string;
  projected_net_cash_flow: string;
  cumulative_net_cash_flow: string;
  projected_cash_balance: string;
  projected_investment_value: string;
  projected_tax_escrow: string;
  projected_net_worth: string;
}

export interface OverallForecast {
  assumptions: OverallSettings;
  starting_investment_value: string;
  starting_net_worth: string;
  starting_cash: string;
  lowest_cash_month: string | null;
  lowest_cash_balance: string;
  swept_surplus_total: string;
  points: OverallForecastPoint[];
}

/** One scheduled recurring occurrence with its running cash balance. */
export interface CashFlowCalendarEntry {
  date: string;
  kind: "income" | "payment";
  description: string;
  category: string;
  /** Signed delta applied to the balance (income positive, payment negative). */
  amount: string;
  /** Running balance after applying the delta. */
  balance_after: string;
}

export interface CashFlowCalendarResponse {
  starting_cash: string;
  months: number;
  entries: CashFlowCalendarEntry[];
  ending_balance: string;
  lowest_balance: string;
  lowest_balance_date: string | null;
  assumptions: string;
}

/* --------------------------------- Alerts --------------------------------- */

/** §11.7: one computed alert; ``key`` is stable for dedupe/order. */
export interface AlertItem {
  key: string;
  severity: "info" | "warning" | "critical";
  message: string;
  /** ISO date when the alert is due (bills/dips), else null. */
  due_date: string | null;
}

export interface AlertsResponse {
  /** The date the feed was computed (ISO). */
  as_of: string;
  /** Sorted by severity (critical first), then key. */
  alerts: AlertItem[];
}

/** §12.7zc: the acknowledge result (idempotent — already-acked keys are
 *  not re-counted). */
export interface AlertAckResponse {
  acknowledged: number;
}

/* ----------------------------- Investments -------------------------------- */

export interface WatchlistSuggestionScore {
  ticker: string;
  score: string;
  mom_1d: string;
  mom_3m: string;
  mom_6m: string;
  vol_3m: string;
}

export interface WatchlistSuggestion {
  tickers: string[];
  scores: WatchlistSuggestionScore[];
  notes: string;
  generated_at: string;
  universe_size: number;
}

export interface WatchlistSuggestionResponse {
  suggestion: WatchlistSuggestion | null;
  last_scan: string | null;
  suppressed_reason: string;
  applied: boolean;
}

export interface WatchlistSuggestionApplyResponse {
  suggestion: WatchlistSuggestion;
  watchlist: string[];
}

/* ----------------- Investable-cash advisor (slice B) ----------------- */

/** One asset account's stored balance in the advisor's input summary. */
export interface InvestAdviceBalance {
  account_id: number;
  label: string;
  /** The user-chosen name ("" when unset — label/institution show instead). */
  display_name?: string;
  institution: string;
  kind: AccountKind;
  balance: string | null;
}

/** GET /api/investments/invest-advice — the investable-cash proposal. */
export interface InvestAdvice {
  /** The month the projection targets (YYYY-MM). */
  projection_month: string;
  /** Sum of the recorded asset-account balances. */
  current_cash: string;
  /** The per-account balances the projection started from. */
  balances: InvestAdviceBalance[];
  /** Net scheduled income/payments inside the projection month. */
  scheduled_net: string;
  /** current_cash + scheduled_net. */
  projected_month_end_cash: string;
  /** The emergency-reserve floor the move must keep intact. */
  emergency_reserve: string;
  /** max(0, projected − reserve). */
  surplus: string;
  /** The amount the action acts on (AI-restated when approved). */
  recommended_amount: string;
  /** True when the AI gate approved the move. */
  ai_approved: boolean;
  /** The gate's reasoning ("" when the gate never ran). */
  ai_reason: string;
}

/** POST /api/investments/invest response — what the action created. */
export interface InvestTransferResult {
  transfer_id: number;
  from_account_id: number;
  to_account_id: number;
  amount: string;
  voo_price: string;
  /** True when the ledger deposit recorded (false = already recorded). */
  recorded: boolean;
  message: string;
}

export interface InvestmentForecastPoint {
  month: string;
  contributions: string;
  swept_surplus: string;
  projected_dividends: string;
  projected_value: string;
  projected_gain: string;
  projected_tax_escrow: string;
  after_tax_value: string;
}

export interface InvestmentsForecast {
  assumptions: InvestmentsSettings;
  starting_value: string;
  starting_principal: string;
  swept_surplus_total: string;
  dividend_total: string;
  points: InvestmentForecastPoint[];
}

/** One projection curve for the scenario-comparison chart. */
/** One month on a scenario curve; value is the section's plotted metric. */
export interface ForecastScenarioPoint {
  month: string;
  value: string;
}

export interface ForecastScenarioSeries {
  key: string;
  label: string;
  expected_annual_return: string;
  points: ForecastScenarioPoint[];
}

export interface ForecastScenarios {
  assumptions: InvestmentsSettings;
  starting_value: string;
  starting_principal: string;
  horizon_months: number;
  scenarios: ForecastScenarioSeries[];
}

/* --------------------------- Scenario overlays ---------------------------- */

export interface ScenarioOverlaySeries {
  id: number;
  name: string;
  key: string;
  label: string;
  points: ForecastScenarioPoint[];
  baseline_value: string;
  scenario_value: string;
  delta_at_horizon: string;
}

export interface ScenarioOverlays {
  section: string;
  horizon_months: number;
  baseline_value: string;
  overlays: ScenarioOverlaySeries[];
}

/* ---------------------- Calibration (forecast-vs-actual) ------------------ */

export type CalibrationSection = "incomes" | "payments" | "overall";

/** Projected-vs-realized comparison for one snapshot month. */
export interface CalibrationEntry {
  month: string;
  projected: string;
  /** Null until the month has realized data. */
  actual: string | null;
  /** ``actual − projected``; null until realized. */
  delta: string | null;
  /** Signed error percent; null when the projection is zero. */
  error_percent: string | null;
}

export interface CalibrationSummary {
  section: CalibrationSection;
  metric: string;
  months_compared: number;
  mean_error_percent: string;
  mean_abs_error_percent: string;
  verdict: string;
}

export interface Calibration {
  section: CalibrationSection;
  metric: string;
  entries: CalibrationEntry[];
  summary: CalibrationSummary | null;
}

/**
 * Deterministic low/base/high envelope for the combined forecast: each
 * curve is a full replay of the net-worth chain with the rate assumptions
 * nudged down (low), saved as-is (base) or up (high).
 */
export interface ConfidenceBands {
  horizon_months: number;
  months: string[];
  low: string[];
  base: string[];
  high: string[];
  return_delta_percent: string;
  growth_delta_percent: string;
  inflation_delta_percent: string;
}

export type BaselineMethod = "mean" | "median";

/** Rolling per-category monthly baselines that seed the lever sliders. */
export interface CategoryBaselines {
  categories: Record<string, string>;
  baseline_months: number;
  method: BaselineMethod;
  exclude_outliers: boolean;
}

export interface TaxYearSummary {
  year: number;
  realized_pnl: string;
  dividends: string;
  net_taxable: string;
  estimated_tax: string;
  payouts: string;
}

export interface TaxQuarterSummary {
  year: number;
  quarter: number;
  due_date: string;
  net_taxable: string;
  estimated_tax: string;
}

export interface TaxWashLockView {
  ticker: string;
  unlock_date: string;
  days_remaining: number;
  active: boolean;
}

/** Investments tax center: realized gains, escrow and wash locks. */
export interface InvestmentsTax {
  as_of: string;
  tax_rate: string;
  realized_pnl_total: string;
  dividend_total: string;
  net_taxable_total: string;
  estimated_tax_total: string;
  escrow_accrued: string;
  escrow_swept: string;
  escrow_unswept: string;
  years: TaxYearSummary[];
  quarters: TaxQuarterSummary[];
  wash_locks: TaxWashLockView[];
}

/* ------------------------------ §11.6 tax hub ----------------------------- */

/** §11.6a: the current tax year's safe-harbor tracker. */
export interface TaxSafeHarbor {
  year: number;
  estimated_tax_total: string;
  withheld_total: string;
  paid_to_date: string;
  safe_harbor_target: string;
  status: "on_track" | "short";
  /** ``target − paid_to_date`` floored at zero (decimal string). */
  shortfall: string;
}

/** §11.6b: one wash-sale lock inside a calendar week (same shape as the
 *  flat `TaxWashLockView` row). */
export type TaxWashLockCalendarEntry = TaxWashLockView;

/** §11.6b: a Monday-anchored week holding the locks that unlock within it. */
export interface TaxWashCalendarWeek {
  week_start: string;
  locks: TaxWashLockCalendarEntry[];
}

export interface TaxWashCalendar {
  as_of: string;
  total_locks: number;
  weeks: TaxWashCalendarWeek[];
  next_unlock: TaxWashLockCalendarEntry | null;
}

export interface OverallScenario {
  assumptions: OverallSettings;
  starting_investment_value: string;
  starting_net_worth: string;
  starting_cash: string;
  horizon_months: number;
  scenarios: ForecastScenarioSeries[];
}

/* --------------------------- Sensitivity (tornado) ------------------------ */

export interface SensitivityRequest {
  months?: number;
  return_delta_percent?: string;
  deposit_delta?: string;
  growth_delta_percent?: string;
  inflation_delta_percent?: string;
  payments_delta?: string;
}

export interface SensitivityEntry {
  lever: string;
  label: string;
  delta: string;
  baseline_net_worth: string;
  nudged_net_worth: string;
  net_worth_delta: string;
}

export interface Sensitivity {
  assumptions: OverallSettings;
  horizon_months: number;
  baseline_net_worth: string;
  entries: SensitivityEntry[];
}

/* ------------------------------ Goal solver ------------------------------ */

export interface GoalSolveRequest {
  target_value?: string;
  target_deposit?: string;
  target_return?: string;
  horizon_months?: number;
  target_date?: string;
}

export interface GoalSolve {
  assumptions: InvestmentsSettings;
  starting_value: string;
  solved_deposit: string | null;
  solved_return: string | null;
  months_to_goal: number | null;
  month_label: string | null;
  achieved_value: string | null;
  detail: string;
}

/* -------------------------------- Incomes --------------------------------- */

export interface IncomeMonthPoint {
  month: string;
  income: string;
}

export interface IncomeReport {
  period_start: string;
  period_end: string;
  total_income: string;
  income_by_category: Record<string, string>;
  income_percentages: Record<string, string>;
  monthly: IncomeMonthPoint[];
  transactions: Transaction[];
  /** S4: persisted gross-to-net allocation slices per transaction id. */
  allocations_by_transaction: Record<string, IncomeAllocationSlice[]>;
  /** §12.7zh: income with no bound source (the waterfall's Unassigned). */
  unassigned_income: string;
  unassigned_count: number;
  /** Distinct sources the window's income rows bind to. */
  bound_source_count: number;
}

/* ------------------------- §12.7zl monthly series ------------------------- */

/**
 * One source's income in one calendar month (§12.7zl). The backend emits
 * EVERY month of the window on every row (zeros included) so the chart's
 * x-axis is shared and a stopped payment reads as a drop to zero.
 */
export interface SourceMonthPoint {
  month: string;
  amount: string;
}

/** One income source's monthly series (``Unassigned`` = no bound source). */
export interface SourceMonthlyRow {
  source: string;
  months: SourceMonthPoint[];
  /** The source's total over the window (decimal string). */
  total: string;
}

/** ``GET /api/incomes/sources/monthly`` — the per-source income curves. */
export interface SourceMonthlyResponse {
  period_start: string;
  period_end: string;
  /** The window's calendar months, ascending ("YYYY-MM"). */
  months: string[];
  sources: SourceMonthlyRow[];
}

/** One category's spend in one month (§12.7zl — the stacked chart). */
export interface CategoryMonthPoint {
  category: string;
  amount: string;
}

/** One category's monthly spend series. */
export interface CategoryMonthlyRow {
  category: string;
  months: CategoryMonthPoint[];
  /** The category's total over the window (decimal string). */
  total: string;
}

/** ``GET /api/overall/category-monthly`` — the stacked spend composition. */
export interface CategoryMonthlyResponse {
  period_start: string;
  period_end: string;
  /** The window's calendar months, ascending ("YYYY-MM"). */
  months: string[];
  categories: CategoryMonthlyRow[];
}

/** One month's internal transfer total (§12.7zl). */
export interface TransferMonthPoint {
  month: string;
  amount: string;
}

/** ``GET /api/accounts/transfers/monthly`` — the internal-flow bars. */
export interface TransfersMonthlyResponse {
  /** One point per month from the first to the last transfer (zeros
   *  included — the x-axis is continuous). */
  months: TransferMonthPoint[];
  total_transfers: string;
}

/* ------------------------------- Incomes S4 ------------------------------- */

/** One gross-to-net allocation slice on a transaction (§5.1/R1). */
export interface IncomeAllocationSlice {
  allocation: string;
  amount: string;
}

/** An income source — the R1/R2 "source" axis (§5.1). §12.7zt: the
 *  deposit-bucket income kinds come first — a source is a SOURCE OF
 *  INCOME (salary, rent, dividends, gifts, rewards, refund), with the
 *  legacy taxonomy after them. */
export interface IncomeSource {
  id: number;
  name: string;
  kind:
    | "salary"
    | "rent"
    | "dividends"
    | "gifts"
    | "rewards"
    | "refund"
    | "w2_employer"
    | "self_employed"
    | "gig"
    | "investments"
    | "retirement"
    | "rental"
    | "benefits"
    | "personal"
    | "other_income"
    | "other";
  notes: string;
  created_at: string;
  updated_at: string;
}

export interface IncomeSourcesResponse {
  sources: IncomeSource[];
}

/** PUT /api/incomes/sources/{id}/bind response. */
export interface IncomeSourceBindResponse {
  bound: number;
  message: string;
}

/** One proposed (family → source) pairing for the unassigned income rows (§12.7zk). */
export interface IncomeSourceSuggestion {
  /** Suggested source name (title-case of the family label). */
  name: string;
  /** The proposed kind for the family (§12.7zt: payroll → salary, a rent family → rent, a dividend family → dividends, a gift family → gifts, a refund family → refund, a rewards family → rewards; the rest → other_income). */
  kind:
    | "salary"
    | "rent"
    | "dividends"
    | "gifts"
    | "rewards"
    | "refund"
    | "w2_employer"
    | "self_employed"
    | "gig"
    | "investments"
    | "retirement"
    | "rental"
    | "benefits"
    | "personal"
    | "other_income"
    | "other";
  /** Unassigned rows this family claims. */
  row_count: number;
  /** Total amount of the family's rows (decimal string, cents). */
  amount: string;
  /** Example descriptions (up to 5, shown as context). */
  examples: string[];
  /** Description substrings a bind call uses to match this family's rows. */
  bind_needles: string[];
  /** The existing source id when a same-named source already exists. */
  existing_source_id: number | null;
}

/** GET /api/incomes/sources/suggestions response. */
export interface IncomeSourceSuggestionsResponse {
  suggestions: IncomeSourceSuggestion[];
}

/** The editable allocation vocabulary (KVState-backed, D12). */
export interface AllocationVocabularyResponse {
  allocations: string[];
}

/** One income source's aggregated deposits in the waterfall window. */
export interface WaterfallSourceRow {
  source: string;
  amount: string;
}

/** One allocation's aggregated slice in the waterfall window. */
export interface WaterfallAllocationRow {
  allocation: string;
  amount: string;
}

/** The gross-to-net waterfall report (§5.6 Incomes row, D4/D5/D12). */
export interface IncomeWaterfallResponse {
  period_start: string;
  period_end: string;
  net_deposits: string;
  allocated: string;
  unallocated: string;
  by_source: WaterfallSourceRow[];
  by_allocation: WaterfallAllocationRow[];
  /** Latest W-2 box-1 gross (null until a W-2 document exists). */
  w2_baseline: string | null;
  /** The W-2 issuer ("" when no W-2 exists). */
  w2_issuer: string;
  /** The W-2 tax year (null when no W-2 exists). */
  w2_year: number | null;
  /** Deposits minus the W-2 gross baseline (null without a W-2). */
  deposits_vs_gross: string | null;
}

export interface IncomeForecastPoint {
  month: string;
  projected_income: string;
  cumulative_income: string;
}

export interface IncomeForecast {
  assumptions: IncomesSettings;
  history_monthly_average: string;
  recurring_schedule_count: number;
  baseline_method: BaselineMethod;
  baseline_exclude_outliers: boolean;
  points: IncomeForecastPoint[];
}

/* -------------------------------- Payments -------------------------------- */

export interface PaymentMonthPoint {
  month: string;
  payments: string;
}

export interface PaymentReport {
  period_start: string;
  period_end: string;
  total_payments: string;
  payments_by_category: Record<string, string>;
  payment_percentages: Record<string, string>;
  child_support_paid: string;
  mortgage_paid: string;
  monthly: PaymentMonthPoint[];
  transactions: Transaction[];
  /** §12.7zh: rows in a catchall category (Uncategorized / Other Expenses). */
  uncategorized_count: number;
  uncategorized_amount: string;
}

export interface PaymentForecastPoint {
  month: string;
  projected_payments: string;
  cumulative_payments: string;
}

export interface PaymentForecast {
  assumptions: PaymentsSettings;
  history_monthly_average: string;
  recurring_schedule_count: number;
  baseline_method: BaselineMethod;
  baseline_exclude_outliers: boolean;
  points: PaymentForecastPoint[];
}

/* ------------------------------ Bank imports ------------------------------ */

export interface ImportMapping {
  date: string | null;
  description: string | null;
  amount: string | null;
  debit: string | null;
  credit: string | null;
  category: string | null;
}

export type ImportCategorySource = "bank" | "mapped" | "new" | "rule" | "fallback";

export interface ImportPreviewRow {
  line: number;
  /** ISO date or "" when invalid. */
  date: string;
  description: string;
  /** Signed decimal string ("-45.67") or "" when invalid. */
  amount: string;
  category: string | null;
  category_source: ImportCategorySource;
  /** The bank's own category label (trimmed) when the CSV had one; else null. */
  bank_category: string | null;
  /** §12.7zs: the derive stage's bucket tag (null = untagged). */
  bucket: string | null;
  /** §12.7zs: the derive stage's transfer leg (null = no leg). */
  leg: "outflow" | "inflow" | "transfer" | null;
  /** §12.7zs: the partner line of this row's transfer pair (null = unpaired). */
  leg_partner_line: number | null;
  /** §12.7zu: the income source the derive stage would bind the row to
   *  (null = Unassigned). A duplicate row echoes the original commit's
   *  source. */
  source_id: number | null;
  /** §12.7zzz: the per-cell FLAG map for the STAGED table — each flag
   *  answers "what is missing, and what fixes it" (``account`` /
   *  ``category`` / ``bucket`` / ``leg`` / ``source`` → the human fix
   *  wording). Derived from the same values that fill the cells, so a
   *  flag can never contradict a value. Optional so local fixtures stay
   *  valid; the preview POST always carries it. */
  flags?: Record<string, string>;
  duplicate: boolean;
  errors: string[];
}

export interface ImportPreview {
  columns: string[];
  mapping: ImportMapping;
  rows: ImportPreviewRow[];
  warnings: string[];
  total_rows: number;
  /** Rows with no errors and not duplicate. */
  valid_rows: number;
  duplicate_rows: number;
  invalid_rows: number;
  /** Clean (non-error, non-duplicate) rows proposing a NEW bank category. */
  new_category_rows: number;
  /** The existing account the preview's label matches (D11 rule), or
   *  null when the label matches nothing — the review UI then offers
   *  select-existing or create-new instead of an unbound commit. */
  account_match: Account | null;
}

export interface ImportCommitRow {
  line: number;
  date: string;
  description: string;
  amount: string;
  category: string;
  /** §12.7zo: the review-selected income source (null = unassigned). The
   *  commit validates the id against ``/api/incomes/sources``. */
  source_id?: number | null;
  /** §12.7zp: the existing accounts row THIS row belongs to (the Edit
   *  Selected dialog's per-row re-link). When set it wins over the
   *  request-level bind. */
  account_id?: number | null;
  /** §12.7zr: the row-level transfer-leg override (Edit Selected dialog).
   *  When set it WINS over the plan's auto-pair stamp — the pairing math
   *  still runs; only this row's direction is the user's. */
  leg?: "outflow" | "inflow" | "transfer" | null;
  /** §12.7zzz16: the row-level bucket override (the dialogs' Bucket
   *  select). When set it WINS over the derive stage's sign/kind
   *  derivation — the plan pre-computes it and the commit stamps it. */
  bucket?: "deposit" | "payment" | "loan" | null;
}

/** §12.7zp: one reviewed row going INTO the processing stage (the dry-run
 *  input). The same reviewed state as :class:`ImportCommitRow` plus the
 *  category's suggestion source; the backend returns the plan rows for
 *  these and the commit stamps the same derivations. */
export interface ProcessedInputRow {
  line: number;
  date: string;
  description: string;
  amount: string;
  category: string;
  /** Where the row's category came from (bank/mapped/new/rule/fallback) —
   *  the plan echoes it back so the processed grid shows it. */
  category_source: ImportCategorySource;
  source_id: number | null;
  /** The Edit-Selected dialog's per-row re-link (null = the request-level
   *  bind applies). */
  account_id: number | null;
  /** §12.7zr: the row-level transfer-leg override (Edit Selected dialog;
   *  null = the plan's auto-pair derivation applies). */
  leg: "outflow" | "inflow" | "transfer" | null;
  /** §12.7zzz16: the row-level bucket override (the dialogs' Bucket
   *  select; null = the derive stage's sign/kind derivation applies). */
  bucket: "deposit" | "payment" | "loan" | null;
}

/** §12.7zp: one row as the PROCESSING stage would commit it — every
 *  derivation the commit applies (bucket, account, transfer pairing),
 *  computed by the same functions the commit uses. */
export interface ProcessedRow {
  line: number;
  date: string;
  description: string;
  amount: string;
  category: string | null;
  category_source: ImportCategorySource;
  /** The bucket the commit will tag the transaction with (null = untagged). */
  bucket: "deposit" | "payment" | "loan" | null;
  account_id: number | null;
  /** The resolved accounts row the transaction binds to (null = unbound). */
  account: Account | null;
  source_id: number | null;
  /** §12.7zu: the source's name for display (null = unassigned) — the
   *  derived source (the family-label match) or the review pick. */
  source_name?: string | null;
  /** Transfer-leg state: a pair direction, an unpaired transfer leg, or
   *  null for non-transfer rows. */
  leg: "outflow" | "inflow" | "transfer" | null;
  /** The partner line of this row's transfer pair; null for unpaired rows. */
  leg_partner_line: number | null;
  duplicate: boolean;
  errors: string[];
}

export interface ImportProcessResult {
  rows: ProcessedRow[];
  /** Rows the commit would insert (not duplicates, no errors). */
  importable: number;
  /** Rows already recorded (dedupe-skipped). */
  duplicates: number;
  /** Completed transfer pairs the commit would create. */
  transfers_created: number;
  warnings: string[];
  /** §12.7zv: the Enrich half — the validated category + merchant-rule
   *  proposals for the plan's unruled rows (empty on a fail-safe error or
   *  ``enrich=false``). Optional so local fixtures stay valid; the queue
   *  always receives it from the process POST. */
  suggestions?: AiCategorySuggestion[];
  /** §12.7zv: the fail-safe error string when the enrichment LLM call
   *  failed (empty otherwise; the UI degrades to the manual path). */
  suggest_error?: string;
}

export interface ImportCommitResult {
  imported: number;
  skipped_duplicates: number;
  transaction_ids: number[];
  skipped_lines: number[];
  /** Batch grouping the committed rows (null when nothing was inserted). */
  batch_id: number | null;
}

export interface ImportBatch {
  id: number;
  created_at: string;
  source_kind: "csv" | "statement";
  filename: string;
  account: string;
  source_label: string;
  transaction_count: number;
  reverted_at: string | null;
  /** How many of this batch's rows are still unbound (no account). */
  unbound_count: number;
  /** §12.7zh: the document_imports audit row this batch came from (null
   * for the standalone CSV path) — the consolidated history's join key. */
  document_import_id: number | null;
}

export interface ImportBatchRevertResult {
  batch_id: number;
  reverted: number;
}

/** The result of POST /api/imports/batches/purge — history cleanup. */
export interface ImportBatchPurgeResult {
  purged: number;
}

export interface MerchantRule {
  id: number;
  pattern: string;
  category: string;
  priority: number;
  created_at: string;
  updated_at: string;
}

/** The result of POST /api/imports/rules/rerun (§12.7z). */
export interface RerunRuleEngineResult {
  updated: number;
  skipped: number;
  rules_evaluated: number;
  message: string;
}

/**
 * One AI-proposed category + merchant-rule pairing (§12.7y-next). The
 * service validated the pattern against the unruled descriptions and the
 * category against the seeded/created set before surfacing it.
 */
export interface AiCategorySuggestion {
  /** The rule pattern to seed (lowercase substring). */
  pattern: string;
  /** The target category name (existing, or new when create_category). */
  category: string;
  /** True when the category does not exist yet — the accept creates it. */
  create_category: boolean;
  /** The family's sign: true = deposits (money in), false = spend. */
  is_income: boolean;
  /** The descriptions the proposal was built from (the UI shows them). */
  examples: string[];
  /** One short sentence the AI gives for the pairing. */
  reason: string;
}

/** The result of POST /api/imports/rules/suggestions/accept (§12.7y-next). */
export interface CategorySuggestionAcceptResult {
  /** Whether a NEW category was created by this accept. */
  category_created: boolean;
  /** The created/verified category name. */
  category: string;
  /** The seeded merchant rule (null when the pattern already existed). */
  rule: MerchantRule | null;
  /** Rows the rule engine re-categorized with the new rule. */
  rerun_updated: number;
}

/** One persisted bank-label → app-category mapping (kv_state-backed). */
export interface BankCategoryAlias {
  key: string;
  bank_category: string;
  category: string;
}

export interface ImportAliasesResponse {
  aliases: BankCategoryAlias[];
}

/* --------------------- Document extraction ------------------------------ */

export type DocumentKind = "w2" | "tax_1099" | "mortgage" | "bank_statement";

/** §12.7zxc: the fingerprint-only duplicate check's answer (the ask fires
 *  BEFORE the LLM extraction; a "keep" answer re-runs the preview). */
export interface DocumentDuplicateInfo {
  /** Sniffed or user-chosen kind; "" when the text carries no kind keyword. */
  kind: string;
  /** The sha256 fingerprint the check matched against. */
  fingerprint: string;
  /** Page count of the prepared text. */
  page_count: number;
  /** True when a committed audit row already carries this fingerprint. */
  duplicate: boolean;
  /** The prior import's filename (null when not a duplicate). */
  duplicate_of: string | null;
}

export interface DocumentPreview {
  kind: DocumentKind;
  filename: string;
  source: "pdf-text-layer" | "pdf-ocr" | "pdf-no-text-layer" | "upload-text";
  page_count: number;
  duplicate: boolean;
  duplicate_of: string | null;
  warnings: string[];
  /** Per-kind extraction; money travels as decimal strings. */
  fields: Record<string, unknown>;
  /** Minimum per-page mean OCR confidence (0-100) across OCR'd pages;
   * null when not OCR'd or the TSV sidecar was missing/unparseable. */
  ocr_confidence: number | null;
  /** S1: effective account labels in first-appearance order (one per
   * import group); empty for non-bank kinds. */
  account_labels?: string[];
  /** S1: per-label existing-account match (D11), or null when the label
   * matches nothing and the user must create/choose an account. */
  account_matches?: (Account | null)[];
  /** §12.7zf: per-label SUGGESTED account kind when the statement's own
   * text identifies one (product words or label keywords), else null —
   * the create form pre-fills its Type select from this. Aligned 1:1
   * with ``account_labels``; absent for non-bank kinds. */
  suggested_kinds?: (AccountKind | null)[];
  /** §12.7zzz22 (slice 22): the STRIPPED source lines the extraction
   * actually saw (the boilerplate-stripper's output — a page that strips
   * to nothing keeps its original text). Read-only echo under the review
   * edit form so the user verifies the values against what the model
   * read. Empty when the document carried no text. */
  stripped_text?: string;
}

/** §12.7zzz22 (slice 22): the ``POST /api/documents/match-label`` answer —
 * the existing account an (edited) statement label re-resolves to, or null
 * when the label matches nothing and the user must create/choose one. */
export interface MatchLabelResponse {
  account: Account | null;
}

/** One statement label's parsed account identity (the backend's D11
 *  ``AccountSpec``) — the create-new flow's commit payload. */
export interface AccountSpec {
  institution: string;
  kind: AccountKind;
  /** Digits-only normalized number ("" when the label carries none). */
  account_number: string;
  /** The label verbatim (capped at 120 chars). */
  label: string;
  /** The user's chosen name ("" when unset — label/institution show). */
  display_name: string;
}

/** One account label the commit bound or auto-created (confirmation panel). */
export interface CommittedAccountLabel {
  /** The statement's effective account label, verbatim. */
  label: string;
  /** The accounts row the label's rows are now bound to. */
  account: Account;
}

export interface DocumentCommitResult {
  status: "committed";
  document_id: number | null;
  /** §12.7zh: the document_imports audit row this commit created. */
  audit_id?: number | null;
  imported: number;
  skipped_duplicates: number;
  /** Import batch grouping the bank rows (null for non-bank commits). */
  batch_id: number | null;
  /** Every import batch created by this commit — one per effective account
   * label on a combined multi-account statement; empty for non-bank
   * commits and all-duplicate commits. */
  batch_ids: number[];
  /** Confirmation-panel rows (bank statements only): one per account label
   * whose rows are bound — either to a user-selected/pre-matched account or
   * to an account the commit auto-created. Empty when nothing bound. */
  bound_accounts?: CommittedAccountLabel[];
  /**
   * Mortgage commits only: the suggested recurring-schedule payload the
   * confirmation panel offers as a one-step "Seed monthly schedule"
   * action. Null when the statement cannot seed one (missing or
   * non-positive ``total_payment``).
   */
  schedule_suggestion?: MortgageSuggestion | null;
  warnings: string[];
}

export interface DocumentImport {
  id: number;
  filename: string;
  source_sha256: string;
  kind: string;
  status: string;
  warnings: string[];
  created_at: string;
}

/** A committed W-2/1099 tax record; money boxes are decimal strings or null. */
export interface TaxDocument {
  id: number;
  tax_year: number;
  issuer: string;
  ein: string;
  state: string;
  /** ``"W-2"``, ``"1099-INT"`` or ``"1099-DIV"``. */
  form_type: string;
  box1_wages: string | null;
  box2_federal_withheld: string | null;
  box3_ss_wages: string | null;
  box4_ss_tax: string | null;
  box5_medicare_wages: string | null;
  box6_medicare_tax: string | null;
  box16_state_wages: string | null;
  box17_state_tax: string | null;
  created_at: string;
}

/** One committed mortgage statement; money fields are decimal strings. */
export interface MortgageStatement {
  id: number;
  lender: string;
  loan_number: string;
  /** §12.7zpq (slice B): the loan family — mortgage/auto/student/card.
   *  Optional: the pre-slice payload rows ship no key (they read as
   *  mortgages); the card labels non-mortgage loans once re-committed. */
  loan_type?: "mortgage" | "auto" | "student" | "card";
  statement_date: string | null;
  due_day: number | null;
  total_payment: string | null;
  principal: string | null;
  interest: string | null;
  escrow: string | null;
  remaining_balance: string | null;
  interest_rate_percent: string | null;
  /** §12.7zxn: the loan's maturity date (Account Information section). */
  maturity_date: string | null;
  source_sha256: string;
  created_at: string;
  /**
   * §12.7zxk: the statement's past-payment history — the
   * ``mortgage_statement_payments`` children (the list endpoint queries
   * them per statement; the backend's ``MortgagePaymentResponse``). The
   * import preview's table always had them; the mortgage data views were
   * reading this type without the field, so the captured history never
   * rendered. Optional: the planner's ``model_copy`` replay of an ORM row
   * falls back to empty.
   */
  payments?: MortgagePaymentResponse[];
  /** §12.7zxn: the statement's Transaction Activity lines (the backend's
   * ``MortgageActivityResponse``); same list-response fallback contract
   * as ``payments``. */
  activity?: MortgageActivityResponse[];
}

/** One past-payment row of a committed mortgage statement's history. */
export interface MortgagePaymentResponse {
  payment_date: string | null;
  /** §12.7zvw: the last-month Principal leg (renamed from
   *  ``principal_and_interest``, which always held it). */
  principal: string | null;
  /** §12.7zvw: the last-month Interest leg (renamed from
   *  ``ytd_interest``, which the extraction always filled with it). */
  interest: string | null;
  escrow: string | null;
  total: string | null;
  /** §12.7zvw: the "Paid Year to Date" Interest figure (NEW — the YTD
   *  column's interest leg). */
  ytd_interest: string | null;
  /**
   * §12.7zxn: the breakdown's "Paid Year to Date" column figures.
   * Optional: rows captured before the slice (and the planner's
   * ``model_copy`` replays) carry no YTD data — the table renders "—".
   */
  ytd_principal?: string | null;
  ytd_escrow?: string | null;
  ytd_total?: string | null;
}

/** One Transaction Activity line of a committed mortgage statement (§12.7zxn). */
export interface MortgageActivityResponse {
  date: string | null;
  description: string;
  charges: string | null;
  payments: string | null;
}

/* --------------------------- §11.9 mortgage planner ------------------------ */

/** One amortization month of the payoff plan. */
export interface MortgagePlannerPoint {
  month: string;
  interest: string;
  principal: string;
  extra: string;
  balance: string;
  paid_off: boolean;
}

/** Deterministic month-by-month amortization of one statement. */
export interface MortgagePlannerResponse {
  statement: MortgageStatement;
  monthly_rate_percent: string;
  scheduled_payment: string;
  extra_principal: string;
  months: number;
  paid_off: boolean;
  payoff_month: string | null;
  total_interest: string;
  total_principal: string;
  points: MortgagePlannerPoint[];
  warnings: string[];
}

/**
 * Suggested recurring-schedule payload for one mortgage statement; the
 * shape matches the backend's RecurringEntryCreate, money as a decimal
 * string. The frontend posts it straight to POST /api/tracker/recurring.
 */
export interface MortgageSuggestion {
  kind: "payment";
  description: string;
  category: string;
  amount: string;
  start_date: string;
  duration_months: number;
  cadence: string;
  notes: string;
}

/* ------------------------- S1 accounts backbone --------------------------- */

/** Account kind discriminator (backend ``ACCOUNT_KINDS``). */
export type AccountKind =
  | "checking"
  | "savings"
  | "credit_card"
  | "mortgage"
  | "investment"
  | "employer"
  | "other";

/** One banking/loan/card account (Banking section backbone). */
export interface Account {
  id: number;
  /** §12.7zvv: the financial-institution entity id (the tier above this
   *  account — Capital One, NFCU, BOA). */
  financial_institution_id?: number;
  institution: string;
  kind: AccountKind;
  /** Digits-only normalized account number ("" when none). */
  account_number: string;
  label: string;
  /** The user-chosen name ("" when unset — label/institution show instead). */
  display_name?: string;
  is_asset: boolean;
  interest_rate_percent: string | null;
  lender: string;
  loan_number: string;
  notes: string;
  /** Slice A (§12.7l): the account's latest known balance (null until a
   * statement import or a manual entry records one). Optional so test
   * fixtures and partial builders stay terse — the API always sends it. */
  balance?: string | null;
  /** The YYYY-MM-DD date the stored balance belongs to. */
  balance_as_of?: string | null;
  /** Transactions bound to this account. */
  transaction_count: number;
  created_at: string;
  updated_at: string;
}

export interface AccountsResponse {
  accounts: Account[];
}

/* ---------------- §12.7zvv: the financial-institution tier ---------------- */

/** One financial institution — the entity tier above the accounts
 *  (Capital One, Navy Federal Credit Union). Alias families fold the
 *  name variants onto ONE entity. */
export interface FinancialInstitution {
  id: number;
  /** The canonical institution name (e.g. "Capital One"). */
  canonical_name: string;
  /** The alias variants folded onto this entity (e.g. "NFCU"). */
  aliases: string[];
  created_at: string;
}

export interface FinancialInstitutionsResponse {
  institutions: FinancialInstitution[];
}

/** One calendar month of one account's flows (Banking report). */
export interface AccountActivityPoint {
  month: string;
  inflow: string;
  outflow: string;
  net: string;
  transaction_count: number;
}

/** Per-account monthly in/out series plus unbound-transaction stats. */
export interface AccountActivityResponse {
  account: Account;
  months: AccountActivityPoint[];
  total_inflow: string;
  total_outflow: string;
  total_net: string;
  unbound_transaction_count: number;
  unbound_inflow: string;
  unbound_outflow: string;
}

export interface AccountBindResult {
  bound: number;
  account_id: number;
}

/** One inter-account money movement (S2 / §5.1 / D2+D10). */
export interface TransferRow {
  id: number;
  transfer_date: string;
  amount: string;
  /** Account the money leaves (null while the leg is unbound). */
  from_account_id: number | null;
  /** Account the money enters (null while the leg is unbound). */
  to_account_id: number | null;
  /** Display label for the from side ("" when the account is missing). */
  from_label: string;
  /** Display label for the to side ("" when the account is missing). */
  to_label: string;
  /** Human note for the movement (leg description when auto-paired). */
  note: string;
  /** True when one or both legs are still unbound to an account. */
  partially_bound: boolean;
}

/** The transfer ledger for the Banking report tab. */
export interface TransfersResponse {
  transfers: TransferRow[];
  total_transfers: string;
  /** Number of transfer rows (one per pair, counted once — D2). */
  transfer_count: number;
}

/**
 * PUT /api/accounts/transfers/{id} body — every key present is updated.
 * ``outflow_leg_id``/``inflow_leg_id`` re-link the pair's legs (the
 * outflow leg is the money-leaving side); ``amount`` must then match the
 * outflow leg's magnitude.
 */
export interface TransferUpdate {
  transfer_date?: string;
  amount?: string;
  from_account_id?: number | null;
  to_account_id?: number | null;
  note?: string;
  outflow_leg_id?: number | null;
  inflow_leg_id?: number | null;
}


/** One calendar month of expected-vs-actual deposited income (S3). */
export interface DepositReconciliationRow {
  month: string;
  account_id: number | null;
  account_label: string;
  expected: string;
  actual: string;
  variance: string;
}

/** One transfer's leg-accounting status (S3). */
export interface TransferReconciliationRow {
  transfer: TransferRow;
  paired: boolean;
  flag: string;
}

/** One payment schedule vs the account's bound outflows (S3). */
export interface LoanReconciliationRow {
  description: string;
  category: string;
  account_label: string;
  account_id: number | null;
  expected_monthly: string;
  matched: number;
  mismatched: number;
  unscheduled: number;
  status: "ok" | "review";
}

/** The Banking report's reconciliation summary (S3 / §5.4/R4). */
export interface ReconciliationResponse {
  deposits: DepositReconciliationRow[];
  /** Account-bound income schedules whose expected month realized no
   *  deposit at all (the most recent 3 trailing months; a partial
   *  deposit is a variance, not a miss). */
  missing_deposit_count: number;
  transfers: TransferReconciliationRow[];
  loans: LoanReconciliationRow[];
  flagged_transfer_count: number;
  status: "ok" | "review";
}

/* ------------------------- S5 banking forecast (§5.5) --------------------- */

/** One month of a per-account balance curve (decimal string). */
export interface BankingForecastPoint {
  month: string;
  balance: string;
}

/** One account's historical balance curve + its projection (§5.5). */
export interface BankingForecastCurve {
  account: Account;
  history: BankingForecastPoint[];
  projection: BankingForecastPoint[];
  /** The trailing-average monthly net feeding the projection. */
  average_monthly_net: string;
  /** The final historical balance (the projection's starting point). */
  latest_balance: string;
}

/** The Banking forecast tab's per-account balance curves (§5.5). */
export interface BankingForecastResponse {
  months: number;
  projection_months: number;
  curves: BankingForecastCurve[];
}

/** One loan's latest committed statement + its money rows (D13). */
export interface DebtLoanRow {
  statement: MortgageStatement;
  /**
   * §12.7zxl: the latest statement's past-payment children (statement
   * order) — the card renders the shared history table from them. The
   * statement's own ``payments`` ships ``[]`` (the ORM row has no
   * relationship), so the payload rides its own key.
   */
  payments: MortgagePaymentResponse[];
  /** §12.7zxn/zxo: the statement's Transaction Activity lines (date
   *  order) — the card's expanded detail renders them. */
  activity: MortgageActivityResponse[];
  /** Remaining balance (null when the statement has none). */
  remaining_balance: string | null;
  /** Monthly payment (null when the statement has none). */
  monthly_payment: string | null;
  interest_rate_percent: string | null;
  /**
   * Slice C — reconstructed original balance (the oldest statement's
   * balance; the paydown is the oldest-balance minus the latest).
   * Null without an older statement to anchor on.
   */
  original_balance: string | null;
  /** Slice C — principal paid to date (observed paydown, or the payment
   *  decomposition when no older balance exists). */
  paid_to_date_principal: string;
  /** Slice C — interest the older statements recorded. */
  paid_to_date_interest: string;
  /** Slice C — the planner's total interest to payoff (null when the
   *  planner cannot run: no positive balance/payment or no rate). */
  interest_remaining: string | null;
  /** Slice C — principal + interest paid so far. */
  total_cost_to_date: string;
  /** Slice C — every committed statement for the loan. */
  statements_on_record: number;
  /** Slice C — the planner's payoff month (null when it cannot run). */
  payoff_month: string | null;
  /** Slice C — principal paid over the reconstructed original, one
   *  decimal place (null without an original balance). */
  percent_paid: string | null;
}

/** The combined mortgage/debt summary (D6/D13: two loans, two rows). */
export interface DebtSummaryResponse {
  loans: DebtLoanRow[];
  total_balance: string;
  total_monthly_payment: string;
  /** Loans with a known balance or payment (the countable rows). */
  loan_count: number;
  /** Slice C — combined reconstructed original balance (history loans). */
  total_original_balance: string;
  /** Slice C — combined principal paid to date. */
  total_paid_to_date_principal: string;
  /** Slice C — combined interest paid to date. */
  total_paid_to_date_interest: string;
}

/** One asset account's stored balance in the cash-position summary. */
export interface CashPositionRow {
  account_id: number;
  label: string;
  /** The user-chosen name ("" when unset — label/institution show instead). */
  display_name?: string;
  institution: string;
  kind: AccountKind;
  /** The stored balance (null when no statement or manual entry exists). */
  balance: string | null;
  /** The YYYY-MM-DD date the balance belongs to (null with it). */
  balance_as_of: string | null;
}

/** GET /api/accounts/cash — the true cash view (Slice A / §12.7l). */
export interface CashPositionResponse {
  rows: CashPositionRow[];
  total: string;
  /** The same total the Overall settings can adopt as starting cash. */
  suggested_starting_cash: string;
}

/** PUT /api/tracker/transactions/recategorize response. */
export interface RecategorizeResponse {
  categorized: number;
  message: string;
}
