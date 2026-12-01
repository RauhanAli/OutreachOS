import { Suspense } from "react";

import { AcceptInvite } from "./accept-invite";

export const metadata = { title: "Accept invitation" };

export default function AcceptInvitePage() {
  return (
    <Suspense>
      <AcceptInvite />
    </Suspense>
  );
}
