import { Fragment, type ReactNode } from "react";
import { Link } from "react-router";
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";

const CLAIM = /^(CLM-\d+)$/;

function claimPart(part: string, index: number): ReactNode {
  if (!CLAIM.test(part)) {
    return <Fragment key={index}>{part}</Fragment>;
  }
  return (
    <Link
      key={`${part}-${String(index)}`}
      to={`/claims/${part}`}
      className="claim-id"
    >
      {part}
    </Link>
  );
}

function walk(node: ReactNode): ReactNode {
  if (typeof node === "string" || typeof node === "number") {
    return (
      <>
        {String(node)
          .split(/(CLM-\d+)/)
          .map(claimPart)}
      </>
    );
  }
  if (Array.isArray(node)) {
    return (
      <>
        {node.map((child: ReactNode, index) => (
          <Fragment key={index}>{walk(child)}</Fragment>
        ))}
      </>
    );
  }
  return <>{node}</>;
}

function Block({
  tag: Tag,
  children,
}: Readonly<{
  tag: "p" | "li" | "td" | "th";
  children?: ReactNode;
}>) {
  return <Tag>{walk(children)}</Tag>;
}

export function CopilotMarkdown({ text }: Readonly<{ text: string }>) {
  return (
    <Markdown
      remarkPlugins={[remarkGfm]}
      skipHtml
      components={{
        p: ({ children }) => <Block tag="p">{children}</Block>,
        li: ({ children }) => <Block tag="li">{children}</Block>,
        td: ({ children }) => <Block tag="td">{children}</Block>,
        th: ({ children }) => <Block tag="th">{children}</Block>,
        img: () => null,
        a: ({ href, children }) =>
          href?.startsWith("/claims/") ? (
            <Link to={href} className="claim-id">
              {children}
            </Link>
          ) : (
            <span>{children}</span>
          ),
      }}
    >
      {text}
    </Markdown>
  );
}
