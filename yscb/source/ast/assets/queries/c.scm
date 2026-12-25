;; C 2.0 symbol, call, and include query
(struct_specifier
  name: (type_identifier) @symbol.name
  body: (field_declaration_list)? @symbol.body
) @definition.struct

(enum_specifier
  name: (type_identifier) @symbol.name
  body: (enumerator_list)? @symbol.body
) @definition.enum

(union_specifier
  name: (type_identifier) @symbol.name
  body: (field_declaration_list)? @symbol.body
) @definition.union

(function_definition
  declarator: (function_declarator
    declarator: (identifier) @symbol.name
    parameters: (parameter_list) @symbol.parameters
  )
  body: (compound_statement)? @symbol.body
) @definition.function

(function_definition
  declarator: (pointer_declarator
    declarator: (function_declarator
      declarator: (identifier) @symbol.name
      parameters: (parameter_list) @symbol.parameters
    )
  )
  body: (compound_statement)? @symbol.body
) @definition.function

(declaration
  declarator: (function_declarator
    declarator: (identifier) @symbol.name
    parameters: (parameter_list) @symbol.parameters
  )
) @definition.function

(declaration
  declarator: (pointer_declarator
    declarator: (function_declarator
      declarator: (identifier) @symbol.name
      parameters: (parameter_list) @symbol.parameters
    )
  )
) @definition.function

(call_expression
  function: (_) @call.target
) @call.site

(preproc_include) @import.stmt
