import { ApiError, get, post, setActor } from "../api";
import { mockFetch } from "./helpers";

describe("api client", () => {
  it("sends X-Actor on writes", async () => {
    const calls = mockFetch({ "POST /clients": { id: "1" } });
    setActor("  ops@x  ");
    await post("/clients", { name: "A" });
    expect(calls[0].headers["X-Actor"]).toBe("ops@x");
    expect(calls[0].body).toEqual({ name: "A" });
  });

  it("refuses writes when nobody is named as the actor", async () => {
    const calls = mockFetch({ "POST /clients": { id: "1" } });
    await expect(post("/clients", {})).rejects.toBeInstanceOf(ApiError);
    expect(calls).toHaveLength(0);
  });

  it("drops empty query params and surfaces API error detail", async () => {
    const calls = mockFetch({});
    await expect(get("/observations", { commodity: "UREA", region: "" })).rejects.toThrow("no mock for GET /observations");
    expect(calls[0].url).toBe("/observations?commodity=UREA");
  });
});
