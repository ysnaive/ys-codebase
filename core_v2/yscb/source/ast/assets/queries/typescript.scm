;; TypeScript / TSX 2.0 symbol, heritage, call, import, and export query
(class_declaration
  name: (type_identifier) @symbol.name
  (class_heritage
    (extends_clause value: (_) @symbol.base)?
    (implements_clause (_) @symbol.base)?
  )?
  body: (class_body)? @symbol.body
) @definition.class

(interface_declaration
  name: (type_identifier) @symbol.name
  (extends_type_clause type: (_) @symbol.base)?
  body: (interface_body)? @symbol.body
) @definition.interface

(enum_declaration
  name: (identifier) @symbol.name
  body: (enum_body)? @symbol.body
) @definition.enum

(type_alias_declaration
  name: (type_identifier) @symbol.name
) @definition.type_alias

(function_declaration
  name: (identifier) @symbol.name
  parameters: (formal_parameters) @symbol.parameters
  return_type: (type_annotation)? @symbol.return_type
  body: (statement_block)? @symbol.body
) @definition.function

(method_definition
  name: [(property_identifier) (identifier)] @symbol.name
  parameters: (formal_parameters) @symbol.parameters
  return_type: (type_annotation)? @symbol.return_type
  body: (statement_block)? @symbol.body
) @definition.method

(public_field_definition
  name: [(property_identifier) (identifier)] @symbol.name
  type: (type_annotation)? @symbol.type_expr
) @definition.field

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
