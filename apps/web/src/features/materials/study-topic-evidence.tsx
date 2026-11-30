import type { ReviewExample, TopicSource } from "./study-topic-types";

export function TopicSources({ sources, anchorPrefix }: { sources: TopicSource[]; anchorPrefix?: string }) {
  const documents = new Map<string, TopicSource[]>();
  for (const source of sources) {
    const key = source.source_key ?? source.ref;
    const existing = documents.get(key);
    if (existing) existing.push(source);
    else documents.set(key, [source]);
  }

  return (
    <ul className="asset-study-topic-sources" aria-label="来源摘录" role="list">
      {[...documents].map(([key, excerpts]) => (
        <li key={key}>
          <p className="asset-study-source-title">{excerpts[0]?.title}</p>
          {excerpts.map((source) => (
            <figure
              key={source.ref}
              id={anchorPrefix ? `${anchorPrefix}-${source.ref}` : undefined}
              tabIndex={anchorPrefix ? -1 : undefined}
            >
              <blockquote>{source.quote}</blockquote>
              {source.uri?.startsWith("obsidian://open?") ? (
                <figcaption>
                  <a href={source.uri} aria-label={`在 Obsidian 打开 ${source.title}${source.heading ? ` · ${source.heading}` : ""}`}>
                    {source.heading ? `打开「${source.heading}」` : "在 Obsidian 打开"}
                  </a>
                </figcaption>
              ) : source.heading ? <figcaption>{source.heading}</figcaption> : null}
            </figure>
          ))}
        </li>
      ))}
    </ul>
  );
}

export function OriginalQuote({ example }: { example: ReviewExample }) {
  const { quote, selection_start: start, selection_end: end, material_title: title } = example;
  if (quote === null) return null;
  // The server offsets count Unicode code points, while String.slice uses UTF-16.
  const characters = Array.from(quote);
  const highlighted = start !== null && end !== null && start >= 0 && end > start && end <= characters.length;

  return (
    <figure className="asset-study-original">
      <figcaption>{title ? `原文 · ${title}` : "原文"}</figcaption>
      <blockquote lang={highlighted ? "en" : undefined}>
        {highlighted ? <>
          {characters.slice(0, start).join("")}<mark>{characters.slice(start, end).join("")}</mark>{characters.slice(end).join("")}
        </> : quote}
      </blockquote>
    </figure>
  );
}

export function StudyExample({ example, sources, isVocabulary, showCue = true }: {
  example: ReviewExample;
  sources: Map<string, TopicSource>;
  isVocabulary: boolean;
  showCue?: boolean;
}) {
  const evidence = example.refs.flatMap((ref) => sources.get(ref) ?? []);
  const records = new Map<string, string[]>();
  for (const record of example.records) {
    const existing = records.get(record.label);
    if (existing) existing.push(record.text);
    else records.set(record.label, [record.text]);
  }

  return (
    <div className="asset-study-example">
      {showCue && example.question ? <p className="asset-study-question">{example.question}</p> : null}
      {showCue && (example.quote !== null ? <OriginalQuote example={example} /> : isVocabulary ? (
        <p className="asset-study-context-missing">暂无可定位的原句</p>
      ) : null)}
      {example.sense_reference || records.size ? (
        <dl className="asset-study-records">
          {example.sense_reference ? (
            <div><dt>词义与用法参考</dt><dd>{example.sense_reference}</dd></div>
          ) : null}
          {[...records].map(([label, texts]) => (
            <div key={label}>
              <dt>{label}</dt>
              {texts.map((value) => <dd key={value}>{value}</dd>)}
            </div>
          ))}
        </dl>
      ) : null}
      {evidence.length > 0 ? (
        <details className="asset-study-topic-evidence">
          <summary>查看来源</summary>
          <TopicSources sources={evidence} />
        </details>
      ) : null}
    </div>
  );
}

