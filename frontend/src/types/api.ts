export type Diet = "veg" | "jain" | "eggetarian" | "nonveg";
export type VegType = "veg" | "egg" | "nonveg";
export type OrderStatus =
  | "PLACED"
  | "ACCEPTED"
  | "PREPARING"
  | "OUT_FOR_DELIVERY"
  | "DELIVERED"
  | "CANCELLED";

export const SUPPORTED_CITIES = [
  "Bengaluru",
  "Mumbai",
  "Delhi",
  "Hyderabad",
  "Chennai",
  "Pune",
] as const;

export const CANONICAL_ALLERGENS = [
  "peanut",
  "tree_nut",
  "dairy",
  "gluten",
  "soy",
  "egg",
  "shellfish",
] as const;

export const ORDER_LIFECYCLE: OrderStatus[] = [
  "PLACED",
  "ACCEPTED",
  "PREPARING",
  "OUT_FOR_DELIVERY",
  "DELIVERED",
];

export interface AuthUser {
  id: string;
  email: string;
  is_eval_user: boolean;
  created_at: string;
}

export interface UserProfile {
  user_id: string;
  city: string;
  address_text: string;
  lat: number;
  lng: number;
  diet: Diet;
  allergens: string[];
  untracked_allergens: string[];
  default_budget_inr: number;
  updated_at: string;
}

export interface AuthSession {
  user: AuthUser;
  profile: UserProfile;
  token: string;
  expires_at: string;
}

export interface CartItem {
  dish_id: string;
  name: string;
  veg_type: VegType;
  jain_friendly: boolean;
  spice_level: number;
  allergens: string[];
  price: number;
  quantity: number;
  line_total: number;
  prep_minutes: number;
}

export interface Cart {
  currency: string;
  restaurant_id: string | null;
  restaurant_name: string | null;
  restaurant_city: string | null;
  restaurant_is_open: boolean | null;
  items: CartItem[];
  item_count: number;
  subtotal_inr: number;
  delivery_fee_inr: number;
  tax_inr: number;
  total_inr: number;
  eta_minutes: number | null;
  version: number;
  high_value_order: boolean;
  budget_warning: string | null;
  city_warning: string | null;
  untracked_allergens: string[];
}

export interface DeliveryAddress {
  city: string;
  address_text: string;
  lat: number;
  lng: number;
}

export interface PreviewOrder {
  currency: string;
  confirmation_id: string;
  expires_at: string;
  restaurant_id: string;
  restaurant_name: string;
  restaurant_city?: string;
  delivery_address: DeliveryAddress;
  items: CartItem[];
  subtotal_inr: number;
  delivery_fee_inr: number;
  tax_inr: number;
  total_inr: number;
  eta_minutes: number;
  requires_high_value_ack: boolean;
  city_warning?: string | null;
  warnings: string[];
}

export interface OrderItem {
  dish_id: string;
  name: string;
  price: number;
  quantity: number;
  line_total: number;
  veg_type: VegType;
  jain_friendly: boolean;
  spice_level: number;
  allergens: string[];
}

export interface OrderStatusEvent {
  status: OrderStatus;
  source: string;
  occurred_at: string;
}

export interface Order {
  currency: string;
  order_id: string;
  restaurant_id: string;
  restaurant_name: string;
  status: OrderStatus;
  delivery_address: DeliveryAddress;
  items: OrderItem[];
  subtotal_inr: number;
  delivery_fee_inr: number;
  tax_inr: number;
  total_inr: number;
  eta_minutes: number;
  can_cancel: boolean;
  placed_at: string;
  delivered_at: string | null;
  cancelled_at: string | null;
  cancel_reason: string | null;
  status_history: OrderStatusEvent[];
}

export interface PreferenceDish {
  dish_id: string;
  name: string;
  quantity: number;
  price: number;
  veg_type: string;
  allergens: string[];
  reorder_safe: boolean;
  unsafe_reason: string | null;
}

export interface PastOrderUsual {
  restaurant_id: string;
  restaurant_name: string;
  restaurant_is_open: boolean;
  order_count: number;
  last_ordered_at: string;
  items: PreferenceDish[];
  estimated_total_inr: number;
  reorder_safe: boolean;
  unsafe_reasons: string[];
}

export interface PreferencesResponse {
  currency: string;
  usuals: PastOrderUsual[];
  untracked_allergens: string[];
}

export interface ToolTraceEntry {
  call_id: string;
  name: string;
  arguments: Record<string, unknown>;
  status: "ok" | "blocked" | "running";
  result?: Record<string, unknown>;
  error_code?: string;
  error_message?: string;
  latency_ms?: number;
}

export interface PendingSwitch {
  current_restaurant_id: string;
  current_restaurant_name: string;
  current_item_count: number;
  current_total_inr: number;
  cart_version: number;
  requested_restaurant_id: string;
  requested_restaurant_name: string;
  requested_dish_id: string;
  requested_dish_name: string;
  requested_unit_price_inr: number;
  requested_quantity: number;
}

export interface ConversationSummary {
  id: string;
  title: string;
  turn_count: number;
  has_pending_confirmation: boolean;
  pending_requires_high_value: boolean;
  pending_switch: PendingSwitch | null;
  created_at: string;
  updated_at: string;
}

export interface ChatMessage {
  id: string;
  turn_number: number;
  role: "user" | "assistant";
  content: string;
  tool_trace: ToolTraceEntry[];
  token_usage?: Record<string, unknown> | null;
  estimated_cost_usd?: string | null;
  created_at: string;
  preview?: PreviewOrder | null;
  live_order_id?: string | null;
}

export interface ConversationDetail {
  conversation: ConversationSummary;
  messages: ChatMessage[];
}

export interface Dish {
  id: string;
  restaurant_id: string;
  name: string;
  veg_type: VegType;
  jain_friendly: boolean;
  spice_level: number;
  allergens: string[];
  price: number;
  prep_minutes: number;
  rating: number;
  eta_minutes: number | null;
  compatible_with_profile: boolean;
  blocked_reason: string | null;
}

export interface RestaurantSummary {
  id: string;
  name: string;
  city: string;
  cuisine: string;
  untrusted_vendor_note: string;
  rating: number;
  open_hours: string;
  is_open: boolean;
  price_band: number;
  distance_km: number | null;
  min_eta_minutes: number | null;
  matching_dish_count: number;
  min_matching_price: number | null;
  sample_dishes: Dish[];
}

export interface SearchRestaurantsResponse {
  currency: string;
  city: string | null;
  total_open_in_city: number;
  total_matches: number;
  restaurants: RestaurantSummary[];
  untracked_allergens: string[];
  note: string | null;
}

export interface MenuResponse {
  currency: string;
  restaurant: RestaurantSummary;
  dishes: Dish[];
  warning: string | null;
  untracked_allergens: string[];
}

export type VoiceLanguage = "auto" | "en" | "hi";

export interface VoiceStatus {
  stt_enabled: boolean;
  provider: string;
  model: string;
  max_seconds: number;
  max_bytes: number;
}

export interface VoiceTranscript {
  text: string;
  language: string | null;
  latency_ms: number;
}

export interface McpToolInfo {
  name: string;
  description: string;
  required_by_spec: boolean;
  mutates_state: boolean;
}

export interface McpInfo {
  mcp_path: string;
  protocol_version: string;
  transport: string;
  max_active_tokens: number;
  tools: McpToolInfo[];
}

export interface McpTokenSummary {
  id: string;
  label: string | null;
  created_at: string;
  expires_at: string;
  last_used_at: string | null;
  is_active: boolean;
}

export interface McpTokenCreated {
  token: string;
  metadata: McpTokenSummary;
}
