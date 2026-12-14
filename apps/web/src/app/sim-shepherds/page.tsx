import React from "react";
import { SimShepherdsClient } from "@/components/public/SimShepherdsClient";

import { fetchHomePageData } from "@/lib/api";

export const dynamic = "force-dynamic";

export default async function SimShepherdsPage() {
  const { data } = await fetchHomePageData();
  return <SimShepherdsClient home={data} />;
}
