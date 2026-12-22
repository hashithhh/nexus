import { listDocuments } from "@/lib/documents-api";
import { uploadDocument } from "@/lib/documents";

/** Two invented documents about one product. They disagree on purpose. */
const SAMPLES = ["solstice-field-report.pdf", "solstice-brochure.pdf"];

export const SAMPLE_QUESTION =
  "How long does a Solstice battery last, and do the documents agree?";

/** Upload the samples through the normal route, skipping any already there. */
export async function addSampleDocuments(): Promise<void> {
  const present = new Set((await listDocuments()).map((doc) => doc.filename));
  for (const name of SAMPLES) {
    if (present.has(name)) continue;
    const res = await fetch(`/samples/${name}`);
    if (!res.ok) throw new Error(`Couldn't load ${name}`);
    const blob = await res.blob();
    await uploadDocument(new File([blob], name, { type: "application/pdf" }));
  }
}
