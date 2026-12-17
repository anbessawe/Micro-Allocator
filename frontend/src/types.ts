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
}

export interface DashboardData {
  mode: "paper" | "live";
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

export interface Category {
  id: number;
  name: string;
  description: string;
  is_income: boolean;
  parent_category: string | null;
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
}

export interface ChildSupportPayment {
  id: number;
  date: string;
  amount: string;
  payer: string;
  recipient: string;
  case_number: string;
  notes: string;
}

export interface ChildSupportImpact {
  total_child_support_paid: string;
  child_support_percentage_of_income: string;
  number_of_child_support_payments: number;
  child_support_payments: ChildSupportPayment[];
}

export interface TrackerSummary {
  period_start: string;
  period_end: string;
  total_income: string;
  total_expenses: string;
  net_income: string;
  savings_rate: string;
  health_score: number;
  income_by_category: Record<string, string>;
  expenses_by_category: Record<string, string>;
  income_percentages: Record<string, string>;
  expense_percentages: Record<string, string>;
  child_support: ChildSupportImpact;
}

export interface MonthlyReport {
  report_period: string;
  total_income: string;
  total_expenses: string;
  net_income: string;
  savings_rate: string;
  health_score: number;
  income_by_category: Record<string, string>;
  expenses_by_category: Record<string, string>;
  income_percentages: Record<string, string>;
  expense_percentages: Record<string, string>;
  child_support_analysis: ChildSupportImpact;
}

export interface RecurringEntry {
  id: number;
  kind: "income" | "payment";
  description: string;
  category: string;
  amount: string;
  start_date: string;
  duration_months: number;
  notes: string;
}

export interface RecurringEntryInput {
  kind?: "income" | "payment";
  description?: string;
  category?: string;
  amount?: string;
  start_date?: string;
  duration_months?: number;
  notes?: string;
}

export interface RecurringScenarioEntry {
  amount: string;
  start_date: string;
  duration_months: number;
}

/* ----------------------------- Section settings ---------------------------- */

export interface OverallSettings {
  forecast_months: number;
  savings_target_percent: string;
}

export interface InvestmentsSettings {
  expected_annual_return: string;
  monthly_deposit: string;
  tax_rate: string;
  min_order: string;
  forecast_months: number;
  contribution_months: number;
  splits: Record<string, string>;
  core_weights: Record<string, string>;
  shield_ticker: string;
  watchlist: string[];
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
  child_support_paid: string;
  mortgage_paid: string;
  income_by_category: Record<string, string>;
  income_percentages: Record<string, string>;
  payments_by_category: Record<string, string>;
  payment_percentages: Record<string, string>;
  monthly_cash_flow: MonthlyCashFlowPoint[];
  child_support_payments: ChildSupportPayment[];
  recent_ledger: LedgerEntry[];
  scorecard_verdict: string;
  scorecard_exit_signal: string | null;
  mode: "paper" | "live";
  paused: boolean;
  price_warnings: string[];
}

export interface OverallForecastPoint {
  month: string;
  projected_income: string;
  projected_payments: string;
  projected_net_cash_flow: string;
  cumulative_net_cash_flow: string;
  projected_investment_value: string;
  projected_tax_escrow: string;
  projected_net_worth: string;
}

export interface OverallForecast {
  assumptions: OverallSettings;
  starting_investment_value: string;
  starting_net_worth: string;
  points: OverallForecastPoint[];
}

/* ----------------------------- Investments -------------------------------- */

export interface InvestmentForecastPoint {
  month: string;
  contributions: string;
  projected_value: string;
  projected_gain: string;
  projected_tax_escrow: string;
  after_tax_value: string;
}

export interface InvestmentsForecast {
  assumptions: InvestmentsSettings;
  starting_value: string;
  starting_principal: string;
  points: InvestmentForecastPoint[];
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
  points: IncomeForecastPoint[];
}

export interface IncomeForecastRequest {
  months?: number;
  history_months?: number;
  monthly_growth_percent?: string;
  recurring_monthly_income?: string;
  recurring_entries?: RecurringScenarioEntry[];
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
  child_support_payments: ChildSupportPayment[];
  monthly: PaymentMonthPoint[];
  transactions: Transaction[];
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
  points: PaymentForecastPoint[];
}

export interface PaymentForecastRequest {
  months?: number;
  history_months?: number;
  monthly_inflation_percent?: string;
  recurring_monthly_payments?: string;
  recurring_entries?: RecurringScenarioEntry[];
}

export interface InvestmentForecastRequest {
  months?: number;
  expected_annual_return?: string;
  monthly_deposit?: string;
  tax_rate?: string;
  contribution_months?: number;
}
