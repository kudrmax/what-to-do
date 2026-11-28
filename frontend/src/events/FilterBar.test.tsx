import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

import { createApi, type Settings } from "../api/client";
import { ApiContext } from "../api/queries";
import { FilterBar } from "./FilterBar";
import { useEventFilters } from "./useEventFilters";

function Filters() {
  const filters = useEventFilters();
  return (
    <>
      <FilterBar filters={filters} />
      <output aria-label="Chosen tags">{(filters.query.tags ?? []).join(",")}</output>
    </>
  );
}

describe("the tag filter", () => {
  it("drops a chosen tag once it is no longer in the settings", async () => {
    const api = createApi("");
    vi.spyOn(api, "settings").mockResolvedValue({ priority_wish: "" } as Settings);
    vi.spyOn(api, "sources").mockResolvedValue([]);
    vi.spyOn(api, "tags").mockResolvedValue([{ id: 1, name: "Концерт", description: "", is_fallback: false, visibility: "shown" }]);
    render(
      <ApiContext.Provider value={api}>
        <QueryClientProvider client={new QueryClient()}>
          <MemoryRouter initialEntries={["/?tags=Встреча&tags=Концерт"]}>
            <Filters />
          </MemoryRouter>
        </QueryClientProvider>
      </ApiContext.Provider>,
    );

    await waitFor(() => expect(screen.getByLabelText("Chosen tags").textContent).toBe("Концерт"));
  });
});
