import { useEffect, type ReactNode } from "react";

import { useSettings, useSources, useTags } from "../api/queries";
import { MultiSelectChip, ToggleChip } from "../ui/Chips";
import { SearchField } from "./SearchField";
import type { EventFilters } from "./useEventFilters";

export function FilterBar({ filters, children }: { filters: EventFilters; children?: ReactNode }) {
  const tags = useTags();
  const sources = useSources();
  const wish = useSettings().data?.priority_wish;
  const { query } = filters;
  const current = tags.data?.map((t) => t.name);
  const chosen = query.tags ?? [];
  const kept = current ? chosen.filter((name) => current.includes(name)) : chosen;
  useEffect(() => {
    if (kept.length !== chosen.length) filters.setList("tags", kept);
  });
  return (
    <div className="filter-bar">
      <SearchField value={query.search ?? ""} onChange={filters.setSearch} />
      {children}
      {(wish || query.only_priority) && (
        <ToggleChip label="For you" icon="sparkle" className="chip--priority" tip={wish ? `Only events that fit: ${wish}` : undefined} on={!!query.only_priority} onChange={(on) => filters.setFlag("only_priority", on)} />
      )}
      <MultiSelectChip label="Tags" options={(tags.data ?? []).map((t) => ({ value: t.name, label: t.name }))} selected={kept} onChange={(v) => filters.setList("tags", v)} />
      <MultiSelectChip label="Sources" options={(sources.data ?? []).map((s) => ({ value: s.id, label: s.title }))} selected={query.sources ?? []} onChange={(v) => filters.setList("sources", v)} />
      <ToggleChip label="Only with time" on={!!query.only_timed} onChange={(on) => filters.setFlag("only_timed", on)} />
      <ToggleChip label="Hide multi-day" on={!!query.hide_multiday} onChange={(on) => filters.setFlag("hide_multiday", on)} />
    </div>
  );
}
