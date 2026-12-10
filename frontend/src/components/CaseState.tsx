import { STATE_LABEL, humanize, stateTone } from "../lib/format";
import type { CaseState } from "../lib/types";
import { Badge } from "./ui";

export function CaseStateBadge({ state, reason }: { state: CaseState; reason?: string | null }) {
  return (
    <Badge tone={stateTone(state)} title={reason ? humanize(reason) : undefined}>
      {STATE_LABEL[state]}
    </Badge>
  );
}
