;; JavaScript 2.0 symbol, heritage, call, import, and export query
(class_declaration
  name: (identifier) @symbol.name
  (class_heritage (identifier) @reference.inherits)?
  body: (class_body)? @symbol.body
) @definition.class

(function_declaration
  name: (identifier) @symbol.name
  parameters: (formal_parameters) @symbol.parameters
  body: (statement_block)? @symbol.body
) @definition.function

(method_definition
  name: [(property_identifier) (private_property_identifier) (identifier)] @symbol.name
  parameters: (formal_parameters) @symbol.parameters
  body: (statement_block)? @symbol.body
) @definition.method

(field_definition
  property: [(property_identifier) (private_property_identifier) (identifier)] @symbol.name
) @definition.field

(variable_declarator
  name: (identifier) @symbol.name
  value: (arrow_function
    parameters: (formal_parameters) @symbol.parameters
    body: (_)? @symbol.body
  )
) @definition.function

(variable_declarator
  name: (identifier) @symbol.name
  value: (function_expression
    parameters: (formal_parameters) @symbol.parameters
    body: (_)? @symbol.body
  )
) @definition.function

(variable_declarator
  value: (call_expression
    function: (identifier) @_req (#eq? @_req "require")
  )
) @import.stmt

(call_expression
  function: (_) @call.target
) @call.site

(import_statement) @import.stmt
(export_statement) @export.stmt
