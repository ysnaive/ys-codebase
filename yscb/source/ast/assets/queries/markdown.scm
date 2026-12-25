;; Markdown 2.0 block-layer heading section query
(section
  .
  (atx_heading
    (inline) @symbol.name
  ) @symbol.header
) @definition.section

(setext_heading
  (paragraph) @symbol.name
) @definition.section
