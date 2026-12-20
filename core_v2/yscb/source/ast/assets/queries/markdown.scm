;; Markdown 2.0 block-layer heading symbol query
(atx_heading
  (inline) @symbol.name
) @definition.section

(setext_heading
  (paragraph) @symbol.name
) @definition.section
