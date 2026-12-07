import React from "react";
import ReactMarkdown from "react-markdown";
import remarkMath from "remark-math";
import rehypeKatex from "rehype-katex";
import "katex/dist/katex.min.css";
import { formatAIContent } from "../utils/formatContent";

// Never load images from model output: a document could tell the model to put chat
// content into an image URL, which the browser would fetch without any click
const BLOCKED = ["img"];

export const SmartContent = ({ children, className = "", inline = false }) => {
  const sanitizedContent = formatAIContent(children);

  if (inline) {
    return (
      <span className={`inline-flex items-center justify-center ${className}`}>
        <ReactMarkdown
            disallowedElements={BLOCKED}
            remarkPlugins={[remarkMath]}
            rehypePlugins={[
                [rehypeKatex, { 
                throwOnError: false, 
                strict: false,
                output: 'html' 
                }]
            ]}
            components={{
                p: ({ node, ...props }) => inline ? <span {...props} /> : <p {...props} />,
            }}
        >
            {sanitizedContent}
        </ReactMarkdown>
      </span>
    );
  }

  return (
    <div className={`prose prose-slate dark:prose-invert max-w-none ${className}`}>
      <ReactMarkdown
        disallowedElements={BLOCKED}
        remarkPlugins={[remarkMath]} 
        rehypePlugins={[rehypeKatex]}
      >
        {sanitizedContent}
      </ReactMarkdown>
    </div>
  );
};
