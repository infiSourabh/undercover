import { useEffect, useState } from "react";
import { getJson } from "./api";
import type { Configurations } from "./types";

export function ConfigurationPage() {
  const [body, setBody] = useState<Configurations | null>(null);

  useEffect(() => {
    void getJson<Configurations>("/api/configurations").then((next) => {
      setBody(next);
    });
  }, []);

  if (!body) return <p>Loading the configuration.</p>;

  return (
    <section className="panel">
      <header className="page-header">
        <h2>Configuration</h2>
        <p>The instructions, model and reasoning the claim agent is using.</p>
      </header>
      <p>Current version {body.current}</p>
      {body.versions.map((version) => (
        <article key={version.version}>
          <h3>Version {version.version}</h3>
          <p>
            {version.model} · {version.reasoning_effort}
          </p>
          {version.diff ? (
            <pre>{version.diff}</pre>
          ) : (
            <p>No change from the version before.</p>
          )}
          {version.version === body.current ? (
            <>
              <h3>Working a claim</h3>
              <p className="instructions">{version.instructions}</p>
            </>
          ) : null}
        </article>
      ))}
    </section>
  );
}
