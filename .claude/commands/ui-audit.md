---
description: Analyze existing UI for problems before touching any code — no edits, findings only.
---

Analyze the current UI for: $ARGUMENTS

Do NOT modify any code in this pass. Investigate and report only.

Identify:
1. Visual hierarchy problems (unclear primary action, competing elements)
2. Spacing inconsistencies (values that don't follow the existing spacing scale)
3. Typography problems (inconsistent sizes/weights, unclear scale)
4. Responsive/layout problems at 320/375/768/1024/1440px
5. Usability/conversion problems specific to what this UI is for
6. Accessibility gaps (missing focus states, poor contrast, missing labels)
7. Existing components in the codebase that should be reused instead of rebuilt

Reference the existing design system/component library — note where this screen deviates
from it without a clear reason.

End with a prioritized list: what's actually broken vs. what's a nice-to-have polish item.
