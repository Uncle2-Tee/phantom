export type User = {
  id: string;
  email: string;
  email_verified: boolean;
  totp_enabled: boolean;
  subscription_status: "none" | "active" | string;
};

export type RiskSettings = {
  max_lot: number;
  max_open_trades: number;
  max_daily_loss_pct: number;
  max_drawdown_pct: number;
  require_sl: boolean;
};

export type Account = {
  id: string;
  provider: "local" | "metaapi";
  login: string;
  server: string;
  label: string | null;
  status: "pending" | "active" | "failed";
  is_demo: boolean | null;
  last_error: string | null;
  connected_at: string | null;
  created_at: string;
  risk: RiskSettings;
};

export type BotStatus = {
  status: "stopped" | "starting" | "running" | "paused_risk" | "stopping" | "error";
  balance: number | null;
  equity: number | null;
  open_positions: number | null;
  last_heartbeat: string | null;
  last_error: string | null;
};

export type AccountCreate = {
  provider: "local" | "metaapi";
  login: string;
  server: string;
  password: string;
  label?: string;
};

export type BillingStatus = {
  has_access: boolean;
  enforced: boolean;
  status: "none" | "active" | "non_renewing" | "past_due" | "cancelled" | "disputed";
  plan: "monthly" | "yearly" | null;
  current_period_end: string | null;
  access_until: string | null;
  cancel_at_period_end: boolean;
  can_cancel: boolean;
};

export type Plan = { key: "monthly" | "yearly"; interval: "month" | "year"; price: string | null; available: boolean };

export type RangeKey = "1d" | "7d" | "30d" | "90d" | "all";

export type EquityPoint = { t: string; equity: number; balance: number | null };

export type EquitySummary = {
  start_equity: number;
  end_equity: number;
  profit: number;          // net of deposits and withdrawals
  return_pct: number | null; // Modified Dietz, net of deposits and withdrawals
  max_drawdown_pct: number;
  high: number;
  low: number;
  net_cashflow: number;
  cashflows: { t: string; amount: number }[];
  from: string;
  to: string;
};

export type EquityResponse = { range: RangeKey; points: EquityPoint[]; summary: EquitySummary | null };

export type TradeStats = {
  range: RangeKey;
  trades: number;
  wins?: number;
  losses?: number;
  win_rate_pct?: number;
  net_profit?: number;
  profit_factor?: number | null;
  avg_win?: number | null;
  avg_loss?: number | null;
  best?: number;
  worst?: number;
  avg_hold_seconds?: number | null;
};

export type Trade = {
  id: string;
  position_id: string;
  symbol: string;
  side: "buy" | "sell";
  volume: number;
  open_time: string;
  open_price: number;
  close_time: string | null;
  close_price: number | null;
  sl: number | null;
  tp: number | null;
  profit: number | null;
  commission: number | null;
  swap: number | null;
  status: "open" | "closed";
};

export type TradesPage = { items: Trade[]; has_more: boolean };

export type AlertGroup = "risk_pause" | "bot_error" | "billing";
export type AlertPrefs = Record<AlertGroup, { email: boolean; telegram: boolean }>;

export type NotificationsOverview = {
  email: { address: string; verified: boolean };
  telegram: { available: boolean; linked: boolean; enabled: boolean; username: string | null };
  prefs: AlertPrefs;
};

export type ParamValue = number | boolean | string;
export type ParamDef = {
  key: string; label: string; kind: "int" | "float" | "bool" | "choice"; default: ParamValue;
  min?: number; max?: number; step?: number; choices?: string[] | null; help?: string;
};
export type StrategyInfo = {
  name: string; title: string; description: string; provenance: string;
  fidelity: "original" | "port" | "interpreted"; needs_ticks: boolean; params: ParamDef[];
};
export type StrategyMode = "manual" | "auto";
export type StrategyCatalog = {
  strategies: StrategyInfo[]; timeframes: string[]; instruments: string[]; max_risk_pct: number;
  modes: { key: StrategyMode; title: string }[];
};
export type AccountStrategy = {
  mode: StrategyMode;
  /** "auto" when the engine chooses; omit it when saving in auto mode. */
  strategy: string | null;
  symbol: string; timeframe: string; params: Record<string, ParamValue>;
  risk_pct: number; max_spread_points: number;
};
