;; Python 2.0 symbol, inheritance, call, and import query
(class_definition
  name: (identifier) @symbol.name
  superclasses: (argument_list
    [(identifier) (attribute)] @symbol.base
  )?
  body: (block
    .
    (expression_statement
      (string) @symbol.doc)?
  )? @symbol.body
) @definition.class

(class_definition
  body: (block
    (expression_statement
      (assignment
        left: (identifier) @symbol.name
        type: (type)? @symbol.type_expr
      ) @definition.field
    )
  )
)

(function_definition
  name: (identifier) @symbol.name
  parameters: (parameters) @symbol.parameters
  return_type: (type)? @symbol.return_type
  body: (block
    .
    (expression_statement
      (string) @symbol.doc)?
  )? @symbol.body
) @definition.function

(assignment
  left: (attribute
    object: (identifier) @_self (#eq? @_self "self")
    attribute: (identifier) @symbol.name
  )
  type: (type)? @symbol.type_expr
) @definition.field

(call
  function: [(identifier) (attribute)] @call.target
) @call.site

(import_statement) @import.stmt
(import_from_statement) @import.stmt
