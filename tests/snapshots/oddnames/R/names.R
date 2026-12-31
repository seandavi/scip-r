#⌄ enclosing_range_start scip-r cran oddnames 0.1.0 `f<-`().
 `f<-` <- function(x, value) x
#^^^^^ definition scip-r cran oddnames 0.1.0 `f<-`().
#      kind Function
#      signature_documentation
#      > `f<-`(x, value)
#      documentation
#      > `f<-` <- function(x, value) x
#      documentation
#      > @export
#                  ^ definition local 0
#                     ^^^^^ definition local 1
#                            ^ reference local 0
#                            ⌃ enclosing_range_end scip-r cran oddnames 0.1.0 `f<-`().
#⌄ enclosing_range_start scip-r cran oddnames 0.1.0 `g<-`().
 "g<-" <- function(x, value) x
#^^^^^ definition scip-r cran oddnames 0.1.0 `g<-`().
#      kind Function
#      signature_documentation
#      > `g<-`(x, value)
#      documentation
#      > "g<-" <- function(x, value) x
#      documentation
#      > @export
#                  ^ definition local 2
#                     ^^^^^ definition local 3
#                            ^ reference local 2
#                            ⌃ enclosing_range_end scip-r cran oddnames 0.1.0 `g<-`().
#⌄ enclosing_range_start scip-r cran oddnames 0.1.0 `print.demo`().
 print.demo <- function(x, ...) invisible(x)
#^^^^^^^^^^ definition scip-r cran oddnames 0.1.0 `print.demo`().
#           kind Function
#           signature_documentation
#           > print.demo(x, ...)
#           documentation
#           > print.demo <- function(x, ...) invisible(x)
#           documentation
#           > @export
#           relationship scip-r . base . print(). implementation
#                       ^ definition local 4
#                               ^^^^^^^^^ reference scip-r . base . invisible().
#                                         ^ reference local 4
#                                          ⌃ enclosing_range_end scip-r cran oddnames 0.1.0 `print.demo`().
#⌄ enclosing_range_start scip-r cran oddnames 0.1.0 `[.demo`().
 "[.demo" <- function(x, i) `f<-`(x, i)
#^^^^^^^^ definition scip-r cran oddnames 0.1.0 `[.demo`().
#         kind Function
#         signature_documentation
#         > `[.demo`(x, i)
#         documentation
#         > "[.demo" <- function(x, i) `f<-`(x, i)
#         relationship scip-r . base . `[`(). implementation
#                     ^ definition local 5
#                        ^ definition local 6
#                           ^^^^^ reference scip-r cran oddnames 0.1.0 `f<-`().
#                                 ^ reference local 5
#                                    ^ reference local 6
#                                     ⌃ enclosing_range_end scip-r cran oddnames 0.1.0 `[.demo`().
#⌄ enclosing_range_start scip-r cran oddnames 0.1.0 `%+%`().
 `%+%` <- function(a, b) p.adjust(a) + base::`[[`(b, 1)
#^^^^^ definition scip-r cran oddnames 0.1.0 `%+%`().
#      kind Function
#      signature_documentation
#      > `%+%`(a, b)
#      documentation
#      > `%+%` <- function(a, b) p.adjust(a) + base::`[[`(b, 1)
#      documentation
#      > @export
#                  ^ definition local 7
#                     ^ definition local 8
#                        ^^^^^^^^ reference scip-r . stats . `p.adjust`().
#                                 ^ reference local 7
#                                            ^^^^ reference scip-r . base . `[[`().
#                                                 ^ reference local 8
#                                                     ⌃ enclosing_range_end scip-r cran oddnames 0.1.0 `%+%`().
#⌄ enclosing_range_start scip-r cran oddnames 0.1.0 `a b`.
 `a b` <- 1
#^^^^^ definition scip-r cran oddnames 0.1.0 `a b`.
#      kind Variable
#      documentation
#      > `a b` <- 1
#      documentation
#      > @export
#         ⌃ enclosing_range_end scip-r cran oddnames 0.1.0 `a b`.
#⌄ enclosing_range_start scip-r cran oddnames 0.1.0 `tick``ed`.
 `tick\`ed` <- 2
#^^^^^^^^^^ definition scip-r cran oddnames 0.1.0 `tick``ed`.
#           kind Variable
#           documentation
#           > `tick\`ed` <- 2
#              ⌃ enclosing_range_end scip-r cran oddnames 0.1.0 `tick``ed`.
#⌄ enclosing_range_start scip-r cran oddnames 0.1.0 `café`.
 café <- 3
#^^^^^ definition scip-r cran oddnames 0.1.0 `café`.
#      kind Variable
#      documentation
#      > café <- 3
#         ⌃ enclosing_range_end scip-r cran oddnames 0.1.0 `café`.
#⌄ enclosing_range_start scip-r cran oddnames 0.1.0 `.hidden`().
 .hidden <- function(x) `names<-`(x, stats::"p.adjust"(x))
#^^^^^^^ definition scip-r cran oddnames 0.1.0 `.hidden`().
#        kind Function
#        signature_documentation
#        > .hidden(x)
#        documentation
#        > .hidden <- function(x) `names<-`(x, stats::"p.adjust"(x))
#                    ^ definition local 9
#                       ^^^^^^^^^ reference scip-r . base . `names<-`().
#                                 ^ reference local 9
#                                           ^^^^^^^^^^ reference scip-r . stats . `p.adjust`().
#                                                      ^ reference local 9
#                                                        ⌃ enclosing_range_end scip-r cran oddnames 0.1.0 `.hidden`().
 
#⌄ enclosing_range_start scip-r cran oddnames 0.1.0 `my.class`#
 setClass("my.class", representation(n.max = "numeric"))
#^^^^^^^^ reference scip-r . base . setClass().
#         ^^^^^^^^^^ definition scip-r cran oddnames 0.1.0 `my.class`#
#                    kind Class
#                    documentation
#                    > setClass("my.class", representation(n.max = "numeric"))
#                    documentation
#                    > @export
#                     ^^^^^^^^^^^^^^ reference scip-r . base . representation().
#                                                      ⌃ enclosing_range_end scip-r cran oddnames 0.1.0 `my.class`#
#⌄ enclosing_range_start scip-r cran oddnames 0.1.0 child#
 setClass("child", contains = "my.class")
#^^^^^^^^ reference scip-r . base . setClass().
#         ^^^^^^^ definition scip-r cran oddnames 0.1.0 child#
#                 kind Class
#                 documentation
#                 > setClass("child", contains = "my.class")
#                 relationship scip-r cran oddnames 0.1.0 `my.class`# implementation
#                                       ⌃ enclosing_range_end scip-r cran oddnames 0.1.0 child#
#⌄ enclosing_range_start scip-r cran oddnames 0.1.0 area().
 setGeneric("area", function(shape, other) standardGeneric("area"))
#^^^^^^^^^^ reference scip-r . base . setGeneric().
#           ^^^^^^ definition scip-r cran oddnames 0.1.0 area().
#                  kind Function
#                  signature_documentation
#                  > area(shape, other)
#                  documentation
#                  > setGeneric("area", function(shape, other) standardGeneric("area"))
#                            ^^^^^ definition local 10
#                                   ^^^^^ definition local 11
#                                          ^^^^^^^^^^^^^^^ reference scip-r . base . standardGeneric().
#                                                                 ⌃ enclosing_range_end scip-r cran oddnames 0.1.0 area().
#⌄ enclosing_range_start scip-r cran oddnames 0.1.0 `area,my.class,data.frame-method`().
 setMethod("area", signature("my.class", "data.frame"), function(shape, other) 1)
#^^^^^^^^^ reference scip-r . base . setMethod().
#          ^^^^^^ definition scip-r cran oddnames 0.1.0 `area,my.class,data.frame-method`().
#                 kind Method
#                 signature_documentation
#                 > area(shape, other)
#                 documentation
#                 > setMethod("area", signature("my.class", "data.frame"), function(shape, other) 1)
#                 documentation
#                 > @export
#                 relationship scip-r cran oddnames 0.1.0 area(). implementation
#                  ^^^^^^^^^ reference scip-r . base . signature().
#                                                                ^^^^^ definition local 12
#                                                                       ^^^^^ definition local 13
#                                                                               ⌃ enclosing_range_end scip-r cran oddnames 0.1.0 `area,my.class,data.frame-method`().
#⌄ enclosing_range_start scip-r cran oddnames 0.1.0 `area,my.class-method`().
 setMethod("area", "my.class", function(shape, other) 2)
#^^^^^^^^^ reference scip-r . base . setMethod().
#          ^^^^^^ definition scip-r cran oddnames 0.1.0 `area,my.class-method`().
#                 kind Method
#                 signature_documentation
#                 > area(shape, other)
#                 documentation
#                 > setMethod("area", "my.class", function(shape, other) 2)
#                 documentation
#                 > @export
#                 relationship scip-r cran oddnames 0.1.0 area(). implementation
#                                       ^^^^^ definition local 14
#                                              ^^^^^ definition local 15
#                                                      ⌃ enclosing_range_end scip-r cran oddnames 0.1.0 `area,my.class-method`().
#⌄ enclosing_range_start scip-r cran oddnames 0.1.0 `[,my.class-method`().
 setMethod("[", "my.class", function(x, i, ...) x)
#^^^^^^^^^ reference scip-r . base . setMethod().
#          ^^^ definition scip-r cran oddnames 0.1.0 `[,my.class-method`().
#              kind Method
#              signature_documentation
#              > `[`(x, i, ...)
#              documentation
#              > setMethod("[", "my.class", function(x, i, ...) x)
#              documentation
#              > @export
#                                    ^ definition local 16
#                                       ^ definition local 17
#                                               ^ reference local 16
#                                                ⌃ enclosing_range_end scip-r cran oddnames 0.1.0 `[,my.class-method`().
 
#⌄ enclosing_range_start scip-r cran oddnames 0.1.0 Counter.
#⌄ enclosing_range_start scip-r cran oddnames 0.1.0 Counter#
 Counter <- R6::R6Class("Counter", public = list(
#^^^^^^^ definition scip-r cran oddnames 0.1.0 Counter.
#        kind Variable
#        documentation
#        > Counter <- R6::R6Class("Counter", public = list(
#        documentation
#        > @export
#               ^^^^^^^ reference scip-r . R6 . R6Class().
#                       ^^^^^^^^^ definition scip-r cran oddnames 0.1.0 Counter#
#                                 kind Class
#                                 documentation
#                                 > Counter <- R6::R6Class("Counter", public = list(
#                                 documentation
#                                 > @export
#                                           ^^^^ reference scip-r . base . list().
#  ⌄ enclosing_range_start scip-r cran oddnames 0.1.0 Counter#`n.max`.
   n.max = 0,
#  ^^^^^ definition scip-r cran oddnames 0.1.0 Counter#`n.max`.
#        kind Field
#        documentation
#        > n.max = 0
#        documentation
#        > @export
#          ⌃ enclosing_range_end scip-r cran oddnames 0.1.0 Counter#`n.max`.
#  ⌄ enclosing_range_start scip-r cran oddnames 0.1.0 Counter#`add.one`().
   add.one = function() self$n.max + 1
#  ^^^^^^^ definition scip-r cran oddnames 0.1.0 Counter#`add.one`().
#          kind Method
#          signature_documentation
#          > add.one()
#          documentation
#          > add.one = function() self$n.max + 1
#          documentation
#          > @export
#                            ^^^^^ reference scip-r cran oddnames 0.1.0 Counter#`n.max`.
#                                    ⌃ enclosing_range_end scip-r cran oddnames 0.1.0 Counter#`add.one`().
 ))
# ⌃ enclosing_range_end scip-r cran oddnames 0.1.0 Counter.
# ⌃ enclosing_range_end scip-r cran oddnames 0.1.0 Counter#
 
