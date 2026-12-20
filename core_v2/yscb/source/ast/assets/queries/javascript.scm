;; JavaScript 2.0 symbol, heritage, call, import, and export query
(class_declaration
  name: (identifier) @symbol.name
  (class_heritage (identifier) @symbol.base)?
  body: (class_body)? @symbol.body
) @definition.class

(function_declaration
  name: (identifier) @symbol.name
  parameters: (formal_parameters) @symbol.parameters
  body: (statement_block)? @symbol.body
) @definition.function

(method_definition
  name: [(property_identifier) (identifier)] @symbol.name
  parameters: (formal_parameters) @symbol.parameters
  body: (statement_block)? @symbol.body
) @definition.method

(variable_declarator
  name: (identifier) @symbol.name
  value: (arrow_function
    parameters: (formal_parameters) @symbol.parameters
    body: (_)? @symbol.body
  )
) @definition.function

(call_expression
  function: (_) @call.target
) @call.site

(import_statement) @import.stmt
(export_statement) @export.stmt
