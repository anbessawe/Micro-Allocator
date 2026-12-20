import { useNavigate } from "react-router-dom";

import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";

export interface TabDefinition {
  value: string;
  label: string;
}

interface SectionTabsProps {
  section: string;
  tab: string;
  tabs?: TabDefinition[];
}

const DEFAULT_TABS: TabDefinition[] = [
  { value: "report", label: "Report" },
  { value: "forecast", label: "Forecast" },
  { value: "settings", label: "Settings" },
];

export function SectionTabs({
  section,
  tab,
  tabs = DEFAULT_TABS,
}: SectionTabsProps) {
  const navigate = useNavigate();
  const active = tabs.some((item) => item.value === tab)
    ? tab
    : tabs[0].value;
  return (
    <Tabs
      value={active}
      onValueChange={(value) => navigate(`/${section}/${value}`)}
    >
      <TabsList aria-label={`${section} views`}>
        {tabs.map((item) => (
          <TabsTrigger key={item.value} value={item.value}>
            {item.label}
          </TabsTrigger>
        ))}
      </TabsList>
    </Tabs>
  );
}
