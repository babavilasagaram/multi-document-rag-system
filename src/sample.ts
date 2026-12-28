import type { DocumentRecord } from "./api/types";
import type { ResearchAnswer } from "./api/client";

// Handwritten examples. No provider requests or account credentials in sample mode.
export const sampleLibrary = [
  [
    "Attention Is All You Need",
    "Papers",
    "How does the decoder use attention?",
    "Masked self-attention lets each position use earlier outputs without seeing future tokens.",
    "Cross-attention connects predictions to the input by attending to the encoder’s output.",
  ],
  [
    "Earth Systems",
    "Reports",
    "What drives ocean currents?",
    "Surface currents are driven mainly by wind.",
    "Temperature and salinity affect seawater density and help drive deep currents.",
  ],
  [
    "Form & Space",
    "Books",
    "How does light shape a room?",
    "Daylight reveals edges and creates a sense of depth.",
    "A deep opening softens glare and throws long shadows.",
  ],
  [
    "Machine Learning",
    "Books",
    "How is a model evaluated?",
    "Hold out examples that were excluded from training.",
    "Compare predictions against the labels on those unseen examples.",
  ],
  [
    "Deep Learning",
    "Papers",
    "What do neural networks learn?",
    "Early layers can recognize local patterns such as edges.",
    "Later layers combine patterns into more complex features.",
  ],
  [
    "Ocean Atlas",
    "Reports",
    "Why do waves break?",
    "As waves enter shallow water, they slow down.",
    "The crest steepens and eventually topples forward.",
  ],
  [
    "Grid Systems",
    "Notes",
    "How do grids help readers?",
    "Columns establish a consistent alignment.",
    "Spacing groups related elements and guides the eye.",
  ],
  [
    "Vector Search",
    "Notes",
    "How does vector search work?",
    "An embedding model maps text to vectors.",
    "A nearest-neighbor search ranks passages by similarity to a query vector.",
  ],
  [
    "Mountain Landscape",
    "Reports",
    "What forms a glacial valley?",
    "A moving glacier erodes the ground beneath it.",
    "Over time, the valley becomes broad and U-shaped.",
  ],
  [
    "Modern Architecture",
    "Books",
    "What is passive cooling?",
    "Shade limits heat gain through windows.",
    "Cross ventilation brings cooler air through a building.",
  ],
  [
    "Astronomical Methods",
    "Papers",
    "How do astronomers measure distance?",
    "Nearby stars appear to shift as Earth orbits the Sun.",
    "A smaller parallax angle means a more distant star.",
  ],
  [
    "Cognitive Systems",
    "Notes",
    "What is working memory?",
    "Working memory keeps information available for a short time.",
    "It supports reasoning while a person completes a task.",
  ],
];
export const sampleDocs: DocumentRecord[] = sampleLibrary.map(([title], i) => ({
  document_id: i + 1,
  version: 1,
  filename: title + ".pdf",
  chunks: 2,
}));
export const samplePassage = (id: number, page: number) =>
  sampleLibrary[id - 1][page === 3 ? 4 : 3];
export function sampleAnswer(question: string, scope: number[]): ResearchAnswer {
  const docs = sampleDocs.filter((d) => !scope.length || scope.includes(d.document_id));
  const words =
    question
      .toLowerCase()
      .match(/[a-z]{4,}/g)
      ?.filter(
        (w) =>
          ![
            "what",
            "does",
            "with",
            "that",
            "from",
            "this",
            "which",
            "where",
            "these",
            "about",
          ].includes(w),
      ) || [];
  const ranked = docs
    .map((d) => ({
      d,
      score: words.filter((w) =>
        sampleLibrary[d.document_id - 1].join(" ").toLowerCase().includes(w),
      ).length,
    }))
    .sort((a, b) => b.score - a.score);
  const best = ranked[0];
  if (!best?.score && !/summari[sz]e|key ideas/i.test(question))
    return {
      question,
      answer_id: "demo-empty",
      answer:
        "This offline sample only searches the example passages. Try “" +
        sampleLibrary[docs[0].document_id - 1][2] +
        "”",
      sources: [],
    };
  const d = best.d;
  const sources = [5, 3].map((page) => ({ ...d, page }));
  const intro = d.document_id === 1 ? "The decoder uses two kinds of attention.\n\n" : "";
  const answer =
    intro +
    sources
      .map(
        (s, i) =>
          (d.document_id === 1
            ? "### " + ["Masked self-attention", "Cross-attention"][i] + "\n"
            : "") +
          samplePassage(d.document_id, s.page) +
          " [Source: " +
          s.filename +
          ", Page: " +
          s.page +
          "]",
      )
      .join("\n\n");
  return { question, answer, answer_id: "sample-" + Date.now(), sources };
}
