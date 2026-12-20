;; Markdown 2.0 block-layer unnamed SyntaxRegion query
(minus_metadata) @region.frontmatter

(fenced_code_block
  (info_string (language) @attr.info_string)?
  (code_fence_content) @span.content
) @region.fenced_code_block

(list_item
  (task_list_marker_unchecked) @region.task_checkbox
  (#set! attr.state " ")
) @region.list_item

(list_item
  (task_list_marker_checked) @region.task_checkbox
  (#set! attr.state "x")
) @region.list_item

(list_item) @region.list_item

(pipe_table) @region.table
(pipe_table_row) @region.table_row
(pipe_table_header) @region.table_row
(html_block) @region.html_block
