import { useLocation, useNavigate } from "react-router-dom";

import { SECTIONS } from "../app/routes";
import { Segmented } from "../ui/Segmented";

const TABS = [SECTIONS.feed, SECTIONS.plans];

/** The two lists the page publishes, unmarked and planned, as tabs; the filters are not carried over. */
export function PhoneTabs() {
  const { pathname } = useLocation();
  const navigate = useNavigate();
  return (
    <Segmented
      role="tabs"
      label="List"
      options={TABS.map((section) => ({ id: section.path, label: section.title }))}
      value={pathname === SECTIONS.plans.path ? SECTIONS.plans.path : SECTIONS.feed.path}
      onChange={(path) => navigate(path)}
    />
  );
}
