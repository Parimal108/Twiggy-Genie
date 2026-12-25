import type {
  AuthSession,
  AuthUser,
  Cart,
  ConversationDetail,
  ConversationSummary,
  Diet,
  MenuResponse,
  Order,
  PreferencesResponse,
  PreviewOrder,
  SearchRestaurantsResponse,
  UserProfile,
} from "../types/api";

export class ApiError extends Error {
  code: string;
  status: number;
  details?: Record<string, unknown>;

  constructor(code: string, message: string, status: number, details?: Record<string, unknown>) {
    super(message);
    this.code = code;
    this.status = status;
    this.details = details;
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  if (init.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const res = await fetch(path, {
    ...init,
    headers,
    credentials: "include",
  });

  if (res.status === 204) {
    return undefined as T;
  }

  let data: unknown = null;
  const ct = res.headers.get("content-type") ?? "";
  if (ct.includes("application/json")) {
    data = await res.json();
  }

  if (!res.ok) {
    const errObj =
      data && typeof data === "object" && "error" in data
        ? (data as { error?: { code?: string; message?: string; details?: Record<string, unknown> } }).error
        : undefined;
    throw new ApiError(
      errObj?.code ?? `HTTP_${res.status}`,
      errObj?.message ?? `Request failed (${res.status})`,
      res.status,
      errObj?.details
    );
  }

  return data as T;
}

export const api = {
  signup(payload: {
    email: string;
    password: string;
    city: string;
    address_text?: string;
    diet: Diet;
    allergens: string[];
    default_budget_inr: number;
  }): Promise<AuthSession> {
    return request<AuthSession>("/api/auth/signup", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  login(payload: { email: string; password: string }): Promise<AuthSession> {
    return request<AuthSession>("/api/auth/login", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  logout(): Promise<void> {
    return request<void>("/api/auth/logout", { method: "POST" });
  },

  me(): Promise<{ user: AuthUser; profile: UserProfile }> {
    return request<{ user: AuthUser; profile: UserProfile }>("/api/auth/me");
  },

  updateProfile(payload: {
    city?: string;
    address_text?: string;
    diet?: Diet;
    allergens?: string[];
    default_budget_inr?: number;
  }): Promise<UserProfile> {
    return request<UserProfile>("/api/v1/profile", {
      method: "PATCH",
      body: JSON.stringify(payload),
    });
  },

  preferences(): Promise<PreferencesResponse> {
    return request<PreferencesResponse>("/api/v1/profile/preferences");
  },

  searchRestaurants(params: Record<string, string | number | boolean | undefined>): Promise<SearchRestaurantsResponse> {
    const qs = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== "") qs.set(k, String(v));
    });
    return request<SearchRestaurantsResponse>(`/api/v1/restaurants?${qs.toString()}`);
  },

  getMenu(restaurantId: string): Promise<MenuResponse> {
    return request<MenuResponse>(`/api/v1/restaurants/${encodeURIComponent(restaurantId)}/menu`);
  },

  getCart(): Promise<Cart> {
    return request<Cart>("/api/v1/cart");
  },

  addCartItem(dishId: string, quantity = 1, switchRestaurant = false): Promise<Cart> {
    return request<Cart>("/api/v1/cart/items", {
      method: "POST",
      body: JSON.stringify({
        dish_id: dishId,
        quantity,
        switch_restaurant: switchRestaurant,
      }),
    });
  },

  updateCartItem(dishId: string, quantity: number): Promise<Cart> {
    return request<Cart>(`/api/v1/cart/items/${encodeURIComponent(dishId)}`, {
      method: "PATCH",
      body: JSON.stringify({ quantity }),
    });
  },

  removeCartItem(dishId: string): Promise<Cart> {
    return request<Cart>(`/api/v1/cart/items/${encodeURIComponent(dishId)}`, {
      method: "DELETE",
    });
  },

  clearCart(): Promise<Cart> {
    return request<Cart>("/api/v1/cart", { method: "DELETE" });
  },

  previewOrder(): Promise<PreviewOrder> {
    return request<PreviewOrder>("/api/v1/orders/preview", { method: "POST" });
  },

  placeOrder(confirmationId: string, highValueConfirmed = false): Promise<Order> {
    return request<Order>("/api/v1/orders", {
      method: "POST",
      body: JSON.stringify({
        confirmation_id: confirmationId,
        high_value_confirmed: highValueConfirmed,
      }),
    });
  },

  listOrders(): Promise<Order[]> {
    return request<Order[]>("/api/v1/orders");
  },

  getOrder(orderId: string): Promise<Order> {
    return request<Order>(`/api/v1/orders/${encodeURIComponent(orderId)}`);
  },

  cancelOrder(orderId: string, reason?: string): Promise<Order> {
    return request<Order>(`/api/v1/orders/${encodeURIComponent(orderId)}/cancel`, {
      method: "POST",
      body: JSON.stringify(reason ? { reason } : {}),
    });
  },

  listConversations(): Promise<ConversationSummary[]> {
    return request<ConversationSummary[]>("/api/v1/conversations");
  },

  getConversation(id: string): Promise<ConversationDetail> {
    return request<ConversationDetail>(`/api/v1/conversations/${encodeURIComponent(id)}`);
  },
};
